"""Async REST klient pro ČEZ Distribuce."""
from __future__ import annotations

import base64
import hashlib
import json
import logging
import re
import secrets
import time
import urllib.parse
import uuid
from collections.abc import Callable
from datetime import datetime
from typing import Any

import aiohttp
from bs4 import BeautifulSoup

try:
    # Jako součást HA balíčku custom_components.cez
    from .const import (
        APP_BUILD_NUMBER,
        APP_VERSION,
        AWS_API_GATEWAY_STATIC_URL,
        MEPAS_AUTHORIZE_URL,
        MEPAS_CLIENT_ID,
        MEPAS_LOGIN_REDIRECT_URI,
        MEPAS_SCOPE,
        MEPAS_TOKEN_EXPIRY_MARGIN_SECONDS,
        MEPAS_TOKEN_URL,
        MEPAS_USERINFO_URL,
    )
except ImportError:
    # Samostatně (diagnostické skripty ve scripts/) - const.py leží ve
    # stejné složce, nebo je natažen přes importlib.
    from const import (
        APP_BUILD_NUMBER,
        APP_VERSION,
        AWS_API_GATEWAY_STATIC_URL,
        MEPAS_AUTHORIZE_URL,
        MEPAS_CLIENT_ID,
        MEPAS_LOGIN_REDIRECT_URI,
        MEPAS_SCOPE,
        MEPAS_TOKEN_EXPIRY_MARGIN_SECONDS,
        MEPAS_TOKEN_URL,
        MEPAS_USERINFO_URL,
    )

_LOGGER = logging.getLogger(__name__)

# ČEZ přesunul centrální autentizaci (CAS/MEPAS) z cas.cez.cz na mepas.cez.cz.
# Starý host pro starý client_id vrací 403 "Aplikace není autorizovaná k použití
# přihlašování pomocí CASu", takže přihlašovací formulář ani pole 'execution'
# neexistují a přihlášení selže.
CAS_BASE_URL = "https://mepas.cez.cz/cas"
RESPONSE_TYPE = "code"
SCOPE = "openid"

# client_id převzat z tlačítka přihlášení na https://dip.cezdistribuce.cz/irj/portal
CEZ_DISTRIBUCE_CLIENT_ID = "emiCuDBbivwYxraX.dip.dip.ext.zak.prod.v1"
CEZ_DISTRIBUCE_BASE_URL = "https://dip.cezdistribuce.cz/irj/portal"
PND_PORTAL_BASE_URL = "https://pnd.cezdistribuce.cz/cezpnd2"
PND_LOGIN_COOLDOWN = 6 * 3600 
PND_ASSEMBLY_PROFILE_CONSUMPTION = -1001
PND_ASSEMBLY_PROFILE_PRODUCTION = -1003

LOGIN_RETRIES = 2

# Mezikroky po přihlášení (Angular aplikace /irj/portal/landing, issue #37).
# Účet s více prostředími (např. Domácnost + Podnikatel pod jedním e-mailem)
# musí po přihlášení vybrat prostředí a partnera; do té doby všechna datová
# API vrací HTTP 200 s prázdným text/html tělem.
LANDING_CHECK_PATH = "landing?path=check"
LANDING_ENVIRONMENTS_PATH = "landing?path=select-environment"
LANDING_MAX_STEPS = 3
# Pořadí, ve kterém se prostředí vybírá automaticky, když volající žádné
# nepředepsal (stávající config entries před issue #37).
_ENVIRONMENT_PRIORITY = ("D", "P", "S", "O", "PND")

# Bez explicitního timeoutu se aiohttp spoléhá na svůj default (300 s) - pokud
# portál na request nikdy neodpoví, celý config flow / update se na několik
# minut zasekne, aniž by to bylo v logu vidět jako chyba. Krátký timeout tohle
# převede na rychlé, viditelné selhání (odchytává ho volající přes
# `except Exception`).
REQUEST_TIMEOUT = aiohttp.ClientTimeout(total=30)


class CezAuthError(Exception):
    """Chyba přihlášení."""


class CezInvalidCredentialsError(CezAuthError):
    """Portál odmítl jméno/heslo - jediná chyba, která má spustit reauth."""


class CezAuthCodeError(CezAuthError):
    """Kód z přihlášení v prohlížeči neprošel výměnou za tokeny.

    Typicky vypršel (CAS ho drží jen krátce) nebo už byl použit -
    uživatel se musí přihlásit znovu."""


class CezApiError(Exception):
    """Obecná chyba API."""
    status_code: int | None = None

    def __init__(self, message: str, status_code: int | None = None) -> None:
        super().__init__(message)
        self.status_code = status_code


class CezMepasForbiddenError(CezApiError):
    """MEPAS/AWS Gateway odmítl partnera nebo EAN oprávněním (HTTP 403)."""

    def __init__(self, message: str) -> None:
        super().__init__(message, status_code=403)


class CezUnexpectedLoginPageError(CezApiError):
    """Po odeslání přihlašovacích údajů nedoběhl řetěz přesměrování na portál.

    Typicky CAS/portál vložil mezikrok, se kterým integrace nepočítá - např.
    výběr účtu, když jeden e-mail má víc účtů (osobní + podnikatelský,
    issue #37). Struktura stránky je zalogovaná přes _describe_page().
    """


class CezPortalUnavailableError(CezApiError):
    """Portál místo API odpovědi vrátil svou obecnou úvodní HTML stránku.

    Stránka „Distribuční portál“ bez formulářů a bez textu o výběru účtu.
    Objevuje se přechodně (typicky v noci, údržba portálu - issue #37,
    komentář z 11. 11. 2026) a po čase sama zmizí. Nejde o mezikrok,
    který by uživatel musel v prohlížeči potvrdit.
    """


class CezSupplyPointUidRejectedError(CezApiError):
    """Portál odmítl UID odběrného místa (HTTP 400, ZDIP-360 „EAN neexistuje
    nebo nemáte oprávnění“) - issue #43.

    Portál může pro stejný EAN časem vrátit jiné UID; s uloženým starým
    UID pak dotazy na detail/odečty selhávají, i když přihlášení i
    odběrné místo jsou v pořádku."""


# Kód/text chyby portálu pro neplatné UID odběrného místa (issue #43).
_UID_REJECTED_MARKERS = ("ZDIP-360", "EAN neexistuje")


class CezPortalNoDataAccessError(CezApiError):
    """Přihlášení prošlo, ale portál pro účet nevrací data odběrných míst.

    Vyhledání odběrných míst vrací i po novém přihlášení HTTP 200 s prázdným
    text/html tělem, přestože landing check žádný mezikrok nevyžaduje
    (issue #41). Typicky účet ČEZ ID nemá v portálu ČEZ Distribuce přiřazené
    žádné odběrné místo - např. jde jen o účet Můj ČEZ (ČEZ Prodej), odběrné
    místo leží v jiné distribuční oblasti (PREdistribuce, EG.D), nebo ještě
    nebylo v portálu přidané.
    """


def extract_supply_points(data: Any) -> list[dict]:
    """Vytáhne seznam odběrných míst z odpovědi get_supply_points()."""
    blocks = (
        (data.get("vstelleBlocks") or {}).get("blocks", [])
        if isinstance(data, dict)
        else []
    )
    return [point for block in blocks for point in block.get("vstelles", [])]


# Klíčová slova, podle kterých v diagnostice odhadujeme, že mezikrok po
# přihlášení je výběr účtu/profilu (issue #37). Jen pro log - na chování
# to nemá vliv.
_ACCOUNT_SELECTION_HINTS = (
    "účet",
    "účtu",
    "profil",
    "podnikatel",
    "fyzická osoba",
    "právnická osoba",
    "vyberte",
    "zvolte",
    "account",
    "select",
)

_EMAIL_RE = re.compile(r"[\w.+-]+@[\w-]+\.[\w.-]+")
_DIGITS_RE = re.compile(r"\d")


def _mask_text(text: str) -> str:
    """Zamaskuje e-maily a číslice (EAN, IČ, čísla účtů) - log jde do issue."""
    return _DIGITS_RE.sub("#", _EMAIL_RE.sub("<email>", text))


def _describe_page(url: str, status: int, html: str) -> dict[str, Any]:
    """Vrátí strukturu neočekávané stránky pro diagnostiku (bez osobních údajů).

    Hodnoty polí, query parametrů ani popisky voleb se nelogují (mohou
    obsahovat jména, IČ, tokeny); jen jejich názvy, typy a počty.
    """
    parsed = urllib.parse.urlparse(url)
    info: dict[str, Any] = {
        "status": status,
        "host": parsed.hostname,
        "path": parsed.path,
        "query_keys": sorted(urllib.parse.parse_qs(parsed.query).keys()),
    }
    soup = BeautifulSoup(html or "", "html.parser")
    info["title"] = _mask_text(soup.title.get_text(strip=True)) if soup.title else None
    info["headings"] = [
        _mask_text(h.get_text(" ", strip=True))[:120]
        for h in soup.find_all(["h1", "h2", "h3"])[:8]
    ]
    forms = []
    for form in soup.find_all("form")[:5]:
        action = urllib.parse.urlparse(form.get("action") or "")
        fields = []
        for field in form.find_all(["input", "select", "button", "textarea"]):
            entry = {
                "tag": field.name,
                "type": field.get("type"),
                "name": field.get("name"),
            }
            if field.name == "select":
                entry["options"] = len(field.find_all("option"))
            fields.append(entry)
        radios: dict[str, int] = {}
        for f in fields:
            if f["type"] in ("radio", "checkbox") and f["name"]:
                radios[f["name"]] = radios.get(f["name"], 0) + 1
        forms.append(
            {
                "id": form.get("id"),
                "method": (form.get("method") or "get").lower(),
                "action_path": action.path or None,
                "fields": fields[:30],
                "radio_groups": radios,
            }
        )
    info["forms"] = forms
    text = soup.get_text(" ", strip=True).lower()
    info["account_selection_hints"] = [h for h in _ACCOUNT_SELECTION_HINTS if h in text]
    info["_text_preview"] = _mask_text(" ".join(soup.get_text(" ", strip=True).split()))[:800]
    return info


def _is_login_form(html: str) -> bool:
    """True, pokud stránka je (znovu) CAS přihlašovací formulář."""
    soup = BeautifulSoup(html or "", "html.parser")
    return bool(
        soup.find("input", {"name": "execution"})
        and soup.find("input", {"type": "password"})
    )


def _is_generic_portal_page(info: dict[str, Any]) -> bool:
    """True pro obecnou HTML stránku portálu bez formuláře a bez nápovědy
    k výběru účtu - přechodná nedostupnost API, ne mezikrok (issue #37)."""
    return (
        not info.get("forms")
        and not info.get("headings")
        and not info.get("account_selection_hints")
    )


def _log_unexpected_page(step: str, url: str, status: int, html: str) -> dict[str, Any]:
    """Zaloguje popis neočekávané stránky (WARNING struktura, DEBUG náhled textu)."""
    info = _describe_page(url, status, html)
    preview = info.pop("_text_preview")
    _LOGGER.warning(
        "ČEZ %s: neočekávaná stránka po přihlášení (možná výběr účtu, issue #37). "
        "Pošlete prosím tento řádek do issue: %s",
        step,
        json.dumps(info, ensure_ascii=False),
    )
    _LOGGER.debug("ČEZ %s: náhled textu stránky (maskováno): %s", step, preview)
    return info


class _InvalidJsonResponse(CezApiError):
    """Odpověď API nebyla validní JSON."""

    def __init__(
        self,
        url: str,
        status: int,
        content_type: str,
        preview: str,
        *,
        empty_body: bool = False,
    ) -> None:
        self.url = url
        self.status = status
        self.content_type = content_type
        self.preview = preview
        self.empty_body = empty_body
        super().__init__(
            f"Neplatná JSON odpověď z {url} "
            f"(HTTP {status}, Content-Type: {content_type}): {preview}"
        )

    @property
    def looks_like_portal_html(self) -> bool:
        """Vrací True, pokud ČEZ místo API dat vrátil HTML portál."""
        return (
            "text/html" in self.content_type.lower()
            or self.preview.lower().lstrip().startswith("<html")
        )


def _response_diagnostics(
    resp: aiohttp.ClientResponse, body_chars: int
) -> dict[str, Any]:
    """Popíše nevalidní odpověď bez těla a tajných hlaviček."""

    def describe_url(url: str) -> dict[str, Any]:
        parsed = urllib.parse.urlparse(url)
        return {
            "host": parsed.hostname,
            "path": parsed.path,
            "query_keys": sorted(urllib.parse.parse_qs(parsed.query).keys()),
        }

    diagnostics: dict[str, Any] = {
        "status": resp.status,
        "url": describe_url(str(resp.url)),
        "content_type": resp.headers.get("Content-Type"),
        "content_length_header": resp.headers.get("Content-Length"),
        "body_chars": body_chars,
        "redirects": [
            {
                "status": previous.status,
                **describe_url(str(previous.url)),
            }
            for previous in resp.history
        ],
    }
    for header in ("Server", "Transfer-Encoding", "Cache-Control"):
        if value := resp.headers.get(header):
            diagnostics[header.lower().replace("-", "_")] = value
    return diagnostics


def _safe_endpoint(url: str) -> str:
    """Vrátí host, cestu a názvy query parametrů bez jejich hodnot."""
    parsed = urllib.parse.urlparse(url)
    query_keys = sorted(urllib.parse.parse_qs(parsed.query).keys())
    query = f"?keys={','.join(query_keys)}" if query_keys else ""
    return f"{parsed.hostname}{parsed.path}{query}"


def _make_pkce_pair() -> tuple[str, str]:
    """Vygeneruje (code_verifier, code_challenge) dle RFC 7636 (S256)."""
    verifier = base64.urlsafe_b64encode(secrets.token_bytes(64)).rstrip(b"=").decode("ascii")
    challenge = base64.urlsafe_b64encode(
        hashlib.sha256(verifier.encode("ascii")).digest()
    ).rstrip(b"=").decode("ascii")
    return verifier, challenge


def make_pkce_pair() -> tuple[str, str]:
    """Veřejná varianta _make_pkce_pair pro config flow."""
    return _make_pkce_pair()


def build_mepas_authorize_url(state: str, code_challenge: str, scope: str) -> str:
    """Authorize URL klienta appky Proud pro přihlášení v prohlížeči.

    Přihlašovací stránka CAS pro tohoto klienta nabízí i Google a Apple
    (delegované přihlášení google_dipprod/apple_dipprod), takže na konci
    každé metody přihlášení je přesměrování na cda://validation/?code=...
    """
    return (
        f"{MEPAS_AUTHORIZE_URL}"
        f"?client_id={MEPAS_CLIENT_ID}"
        f"&response_type=code"
        f"&state={urllib.parse.quote(state, safe='')}"
        f"&code_challenge_method=S256"
        f"&code_challenge={code_challenge}"
        f"&redirect_uri={urllib.parse.quote(MEPAS_LOGIN_REDIRECT_URI, safe='')}"
        f"&scope={urllib.parse.quote(scope, safe='')}"
    )


def parse_mepas_redirect(value: str) -> dict[str, str]:
    """Vytáhne code/state/error z vložené adresy cda://validation/?...

    Přijme celou adresu, jen část za '?' nebo samotný kód. Vrací slovník
    s klíči, které adresa obsahuje (code, state, error, error_description).
    """
    value = (value or "").strip().strip('"').strip("'")
    if not value:
        return {}
    if "=" not in value and "?" not in value and "/" not in value:
        # Uživatel vložil jen samotný kód.
        return {"code": value}
    if "?" in value or "#" in value or "://" in value:
        url = urllib.parse.urlparse(value)
        # Některé prohlížeče/OS vrací parametry ve fragmentu.
        query = url.query or url.fragment
    else:
        # Jen část za '?' (code=...&state=...).
        query = value
    parsed = urllib.parse.parse_qs(query)
    return {
        key: parsed[key][0]
        for key in ("code", "state", "error", "error_description")
        if parsed.get(key) and parsed[key][0]
    }


def decode_jwt_claims(token: str | None) -> dict[str, Any]:
    """Payload JWT bez ověření podpisu.

    Token přišel přímo z token endpointu ČEZ přes TLS, podpis tu nic
    nechrání - claims jen čteme (business_partner, sub, exp). Neplatný
    nebo neprůhledný token vrátí prázdný slovník.
    """
    if not token or token.count(".") < 2:
        return {}
    payload = token.split(".")[1]
    payload += "=" * (-len(payload) % 4)
    try:
        data = json.loads(base64.urlsafe_b64decode(payload.encode("ascii")))
    except (ValueError, UnicodeDecodeError):
        return {}
    return data if isinstance(data, dict) else {}


def extract_business_partners(claims: dict[str, Any]) -> list[str]:
    """Čísla obchodních partnerů z claims tokenu/userinfo (bez duplicit).

    CAS inzeruje claim 'business_partner' (a 'business_partner_shortened');
    může být řetězec, seznam nebo vnořený pod 'attributes'.
    """
    sources = [claims]
    if isinstance(claims.get("attributes"), dict):
        sources.append(claims["attributes"])
    partners: list[str] = []
    for source in sources:
        for key in ("business_partner", "business_partner_shortened"):
            value = source.get(key)
            values = value if isinstance(value, list) else [value]
            for item in values:
                if item is None:
                    continue
                text = str(item).strip()
                if text and text not in partners:
                    partners.append(text)
    return partners


_EAN_RE = re.compile(r"(?<!\d)8591824\d{11}(?!\d)")


def find_eans(data: Any) -> list[str]:
    """Najde v libovolné JSON odpovědi EANy ČEZ Distribuce (8591824 + 11 číslic).

    Používá se na pnd/status, jehož přesnou strukturu neznáme - jen
    nabízí kandidáty do výběru v config flow.
    """
    text = json.dumps(data, ensure_ascii=False) if not isinstance(data, str) else data
    eans: list[str] = []
    for ean in _EAN_RE.findall(text):
        if ean not in eans:
            eans.append(ean)
    return eans


class CezDistribuceApiClient:
    """Async klient pro ČEZ Distribuce REST API."""

    def __init__(
        self,
        username: str,
        password: str,
        session: aiohttp.ClientSession,
        base_url: str = CEZ_DISTRIBUCE_BASE_URL,
        client_id: str = CEZ_DISTRIBUCE_CLIENT_ID,
        portal_environment: tuple[str, str] | None = None,
        refresh_token: str | None = None,
        on_refresh_token: Callable[[str], None] | None = None,
    ) -> None:
        self._username = username or ""
        self._password = password or ""
        self._base_url = base_url
        self._client_id = client_id
        self._session = session

        # Výběr prostředí portálu (environmentId, partnerId), issue #37.
        # Předvolba z config entry; při každém (re)loginu se vybere znovu.
        self._portal_environment = portal_environment
        # Všechny dostupné kombinace prostředí/partner z posledního loginu,
        # prázdné, pokud portál výběr nevyžadoval.
        self.environment_options: list[dict[str, str]] = []
        # True, když předvolené prostředí při posledním loginu portál
        # nenabídl a vybralo se výchozí - volající má prostředí dohledat.
        self.preferred_environment_missing = False

        redirect_url = f"{base_url}/common-api?path=/common/header"
        self._portal_host = urllib.parse.urlparse(base_url).hostname
        # Doslova URL tlačítka "Přihlásit" na anonymní stránce portálu
        # (dip.cezdistribuce.cz/irj/portal), včetně cesty /oidc/oidcAuthorize
        # a pořadí parametrů. Návrat vede přes common/header, který portál
        # používá po přihlášení v prohlížeči.
        self._authorize_url = (
            f"{CAS_BASE_URL}/oidc/oidcAuthorize"
            f"?response_type={RESPONSE_TYPE}"
            f"&redirect_uri={urllib.parse.quote(redirect_url, safe='')}"
            f"&client_id={client_id}"
            f"&scope={SCOPE}"
        )

        # Sdílíme jeden aiohttp session, ale potřebujeme oddělit cookie jary
        self._auth_cookie_jar = aiohttp.CookieJar()
        # PND portál má vlastní SSO session, nezávislou na DIP.
        self._pnd_cookie_jar: aiohttp.CookieJar | None = None
        self._pnd_login_failed_at: float | None = None
        self._anon_cookie_jar = aiohttp.CookieJar()

        # Tokeny pro ČEZ API
        self._api_token: str | None = None
        self._anon_api_token: str | None = None

        # MEPAS/AWS Gateway (appka Proud) - hodinová/15min spotřeba.
        # Token má krátkou platnost (JWT s 'exp'), obnovuje se přes
        # login_mepas() při každém volání get_pnd_* metod, které selžou
        # na neplatný/chybějící token.
        self._mepas_access_token: str | None = None
        self._mepas_installation_id = uuid.uuid4().hex[:16]
        # Refresh token MEPAS (přihlášení v prohlížeči - Google/Apple...).
        # U hesla ho držíme jen v paměti, pokud ho CAS vydá; u přihlášení
        # v prohlížeči je to jediný trvalý přihlašovací údaj a každá jeho
        # obměna (rotace) se hlásí přes on_refresh_token k uložení.
        self._mepas_refresh_token: str | None = refresh_token or None
        self._on_refresh_token = on_refresh_token
        self._mepas_token_expires_at: float | None = None
        self._mepas_id_token: str | None = None
        self._anon_cookies: aiohttp.CookieJar | None = None

    @property
    def has_portal_login(self) -> bool:
        """True, když klient umí přihlášení do portálu (má jméno a heslo).

        Bez něj (přihlášení v prohlížeči) jsou dostupná jen data appky Proud
        (hodinová spotřeba/dodávka) a anonymní odstávky."""
        return bool(self._username and self._password)

    @property
    def mepas_refresh_token(self) -> str | None:
        """Aktuální refresh token MEPAS (po případné rotaci)."""
        return self._mepas_refresh_token

    @property
    def mepas_claims(self) -> dict[str, Any]:
        """Claims z id_tokenu a access tokenu (je-li JWT), id_token má přednost."""
        return {
            **decode_jwt_claims(self._mepas_access_token),
            **decode_jwt_claims(self._mepas_id_token),
        }

    # ------------------------------------------------------------------
    # Přihlášení (portál)
    # ------------------------------------------------------------------

    async def login(self) -> None:
        """Přihlásí se přes CAS OAuth a načte tokeny.

        Pořadí kroků kopíruje prohlížeč (ověřeno diagnostickým skriptem
        scripts/test_mepas_login.py s CEZ_FLOW=browser, issue #24):
          1) GET oidcAuthorize -> CAS přesměruje na login formulář
          2) POST přihlašovacích údajů -> callback -> portál dostane kód
          3) GET /token/get (autentizovaný API token)
          4) anonymní token v čistém sessionu
        """
        _LOGGER.debug("Přihlašuji se do ČEZ Distribuce...")

        # Vyčistit jar z předchozího přihlášení – jinak CAS při druhém a dalším
        # přihlášení v témže procesu rozpozná platnou session, přeskočí
        # přihlašovací formulář a přesměruje rovnou na portál, čímž zmizí
        # pole 'execution' a login selže (viz issue #21).
        self._auth_cookie_jar.clear()

        connector = aiohttp.TCPConnector()
        async with aiohttp.ClientSession(
            connector=connector,
            max_line_size=8190 * 4,
            max_field_size=8190 * 4,
            timeout=REQUEST_TIMEOUT,
        ) as auth_session:
            auth_session._cookie_jar = self._auth_cookie_jar  # noqa: SLF001

            # Krok 1 – GET authorize (jako prohlížeč). Bez SSO session nás
            # CAS přesměruje na /cas/login?service=... s formulářem; resp.url
            # je pak ta login URL, na kterou míří POST v kroku 2.
            _LOGGER.debug("CAS authorize požadavek: endpoint=%s", _safe_endpoint(self._authorize_url))
            async with auth_session.get(self._authorize_url) as resp:
                login_url = str(resp.url)
                html = await resp.text()
                _LOGGER.debug(
                    "CAS authorize odpověď: HTTP=%d endpoint=%s content_type=%s redirects=%d",
                    resp.status,
                    _safe_endpoint(login_url),
                    resp.headers.get("Content-Type", "neznámý"),
                    len(resp.history),
                )
            if "/cas/login" not in login_url:
                raise CezAuthError(
                    f"CAS authorize: neočekávané přesměrování na {login_url!r}"
                )

            soup = BeautifulSoup(html, "html.parser")
            execution_input = soup.find("input", {"name": "execution"})
            if not execution_input:
                raise CezAuthError("Nepodařilo se najít execution token na přihlašovací stránce.")
            execution = execution_input.get("value", "")

            # Krok 2 – POST přihlašovacích údajů. Řetěz přesměrování končí
            # na portálu /irj/portal?code=... - tím je kód doručen a session
            # založená. Landing iView SAP portálu ale ne-browserovému
            # User-Agentu vrací 404 ("Could not open iView. The iView is not
            # compatible with your browser..."); to je kosmetické, cookies
            # jsou nastavené a /token/get níž funguje (issue #24).
            _LOGGER.debug("Odesílám přihlašovací formulář CAS na endpoint=%s", _safe_endpoint(login_url))
            async with auth_session.post(
                login_url,
                data={
                    "username": self._username,
                    "password": self._password,
                    "execution": execution,
                    "_eventId": "submit",
                    "geolocation": "",
                },
            ) as resp:
                landed_on_portal = resp.url.host == self._portal_host
                landed_with_code = landed_on_portal and "code" in resp.url.query
                _LOGGER.debug(
                    "Login POST skončil: HTTP %s, host=%s, path=%s, code=%s, redirectů=%d",
                    resp.status,
                    resp.url.host,
                    resp.url.path,
                    landed_with_code,
                    len(resp.history),
                )
                if resp.status == 404 and landed_with_code:
                    _LOGGER.debug(
                        "Portál vrátil 404 z landing iView, kód doručen - pokračuji"
                    )
                elif resp.status not in (200, 302):
                    html = await resp.text()
                    _log_unexpected_page("login POST", str(resp.url), resp.status, html)
                    raise CezAuthError(f"Přihlášení selhalo, HTTP {resp.status}")
                else:
                    html = await resp.text()
                    if "Nesprávné" in html or "incorrect" in html.lower():
                        raise CezInvalidCredentialsError("Nesprávné přihlašovací údaje.")
                    if not landed_on_portal and _is_login_form(html):
                        # CAS vrátil znovu přihlašovací formulář = údaje
                        # neprošly, jen s jinou hláškou než "Nesprávné".
                        raise CezInvalidCredentialsError("Nesprávné přihlašovací údaje.")
                    if not landed_on_portal:
                        # Řetěz přesměrování zůstal na CAS (mepas.cez.cz) -
                        # CAS chce po uživateli ještě něco (výběr účtu,
                        # souhlas, změna hesla...). Bez toho /token/get
                        # vrátí HTML portálu a chyba by byla matoucí.
                        info = _log_unexpected_page(
                            "login POST", str(resp.url), resp.status, html
                        )
                        raise CezUnexpectedLoginPageError(
                            "Po přihlášení CAS nepřesměroval na portál "
                            f"(zůstal na {info['host']}{info['path']}). "
                            "Pravděpodobně je vyžadován mezikrok, např. výběr účtu."
                        )

            # Krok 3 – načíst API token (autentizovaný)
            token_url = f"{self._base_url}/rest-auth-api?path=/token/get"
            async with auth_session.get(token_url) as resp:
                try:
                    data = await self._read_json_response(resp, token_url)
                except _InvalidJsonResponse as err:
                    if err.looks_like_portal_html:
                        html = await resp.text()
                        page = _describe_page(str(resp.url), resp.status, html)
                        if _is_generic_portal_page(page):
                            # Obecná stránka portálu bez formuláře = API je
                            # dočasně nedostupné (noční údržba), ne výběr
                            # účtu. Nežádat uživatele o hlášení do issue.
                            page.pop("_text_preview", None)
                            _LOGGER.debug(
                                "ČEZ token/get vrátil obecnou stránku portálu: %s",
                                json.dumps(page, ensure_ascii=False),
                            )
                            raise CezPortalUnavailableError(
                                "Portál ČEZ Distribuce je dočasně nedostupný "
                                "(místo API tokenu vrátil úvodní stránku, "
                                "pravděpodobně údržba). Zkusím to znovu později."
                            ) from err
                        _log_unexpected_page("token/get", str(resp.url), resp.status, html)
                        raise CezUnexpectedLoginPageError(
                            "Portál po přihlášení nevydal API token (vrátil HTML). "
                            "Pravděpodobně je vyžadován mezikrok, např. výběr účtu."
                        ) from err
                    raise
                self._api_token = data if isinstance(data, str) else data.get("data") or data.get("token")

            # Krok 3b – mezikroky landing stránky (výběr prostředí, issue #37)
            await self._complete_landing_checks(auth_session)

            # Uložit cookies pro pozdější použití
            self._auth_cookies = auth_session.cookie_jar

        # Krok 4 – anonymní token (nový session bez přihlášení)
        await self.login_anonymous()

        _LOGGER.debug("Přihlášení OK, tokeny načteny.")

    async def login_anonymous(self) -> None:
        """Načte anonymní token portálu (odstávky). Nepotřebuje přihlášení,
        takže funguje i při přihlášení v prohlížeči."""
        async with aiohttp.ClientSession(timeout=REQUEST_TIMEOUT) as anon_session:
            token_url = f"{self._base_url}/anonymous/rest-auth-api?path=/token/get"
            async with anon_session.get(token_url) as resp:
                data = await self._read_json_response(resp, token_url)
                self._anon_api_token = data if isinstance(data, str) else data.get("data") or data.get("token")
            self._anon_cookies = anon_session.cookie_jar

    # ------------------------------------------------------------------
    # Landing mezikroky (výběr prostředí, issue #37)
    # ------------------------------------------------------------------

    async def _landing_request(
        self, session: aiohttp.ClientSession, method: str, path: str
    ) -> Any:
        """Zavolá landing API a rozbalí obálku {statusCode, data} jako frontend."""
        url = f"{self._base_url}/{path}"
        headers = {"X-Request-Token": self._api_token} if self._api_token else {}
        async with session.request(method, url, headers=headers) as resp:
            if method == "POST" and resp.status < 400 and not (await resp.text()).strip():
                # Akce bez návratové hodnoty - výsledek ověří následný check.
                return None
            raw = await self._read_json_response(resp, url)
        if isinstance(raw, dict) and "statusCode" in raw:
            if raw["statusCode"] != 200:
                raise CezApiError(
                    f"Landing {_safe_endpoint(url)} vrátil statusCode={raw['statusCode']}"
                )
            return raw.get("data")
        return raw

    async def _complete_landing_checks(self, session: aiohttp.ClientSession) -> None:
        """Projde kontroly po přihlášení stejně jako landing stránka portálu.

        Účtům bez mezikroků vrátí check anyCheckNeeded=false a nic se neděje.
        Pokud samotný check selže, jen to zalogujeme - u účtů, kterým výběr
        nechybí, to přihlášení rozbít nesmí.
        """
        self.environment_options = []
        self.preferred_environment_missing = False
        selected = False
        for _ in range(LANDING_MAX_STEPS):
            try:
                check = await self._landing_request(session, "GET", LANDING_CHECK_PATH)
            except (CezApiError, aiohttp.ClientError, TimeoutError) as err:
                if selected:
                    raise CezUnexpectedLoginPageError(
                        f"Po výběru prostředí portálu selhala kontrola stavu: {err}"
                    ) from err
                _LOGGER.debug("Landing check se nepodařil, pokračuji bez něj: %r", err)
                return
            if not isinstance(check, dict):
                _LOGGER.debug("Landing check vrátil neočekávaný typ %s.", type(check).__name__)
                return
            _LOGGER.debug(
                "Landing check: anyCheckNeeded=%s environmentSelect=%s "
                "accessConditions=%s spopContract=%s redirectUrl=%s keys=%s",
                check.get("anyCheckNeeded"),
                check.get("environmentSelect"),
                check.get("accessConditions"),
                check.get("spopContract"),
                _safe_endpoint(str(check["redirectUrl"])) if check.get("redirectUrl") else None,
                sorted(check.keys()),
            )
            if check.get("anyCheckNeeded") is False:
                if self._portal_environment and not selected:
                    await self._reapply_preferred_environment(session)
                return
            if check.get("environmentSelect"):
                await self._select_environment_during_login(session)
                selected = True
                continue
            if check.get("accessConditions") or check.get("spopContract"):
                raise CezUnexpectedLoginPageError(
                    "Portál ČEZ Distribuce vyžaduje potvrzení podmínek používání "
                    "nebo smlouvy. Přihlaste se jednou na dip.cezdistribuce.cz "
                    "v prohlížeči a potvrďte je."
                )
            return
        raise CezUnexpectedLoginPageError(
            "Portál ČEZ Distribuce stále vyžaduje výběr prostředí ani po "
            f"{LANDING_MAX_STEPS} pokusech; data by se nenačetla."
        )

    async def _reapply_preferred_environment(self, session: aiohttp.ClientSession) -> None:
        """Prosadí uložené prostředí, i když ho portál nevyžaduje.

        Pokud si portál pamatuje poslední výběr pro celého uživatele (ne jen
        pro session), dvě entries pod jedním účtem by si jinak prostředí
        navzájem přepínaly. Chyba se jen loguje - účtům s jedním prostředím
        nesmí rozbít přihlášení.
        """
        env_id, partner_id = self._portal_environment
        try:
            await self._post_select_environment(session, env_id, partner_id)
        except (CezApiError, aiohttp.ClientError, TimeoutError) as err:
            _LOGGER.debug("Opětovný výběr prostředí %s se nepodařil: %r", env_id, err)
        else:
            _LOGGER.debug("Opětovně vybráno uložené prostředí portálu %s.", env_id)

    async def _post_select_environment(
        self, session: aiohttp.ClientSession, env_id: str, partner_id: str
    ) -> None:
        await self._landing_request(
            session,
            "POST",
            f"{LANDING_ENVIRONMENTS_PATH}/{urllib.parse.quote(env_id)}"
            f"/{urllib.parse.quote(partner_id)}",
        )

    async def _select_environment_during_login(self, session: aiohttp.ClientSession) -> None:
        """Načte nabídku prostředí a vybere předvolené (nebo výchozí)."""
        data = await self._landing_request(session, "GET", LANDING_ENVIRONMENTS_PATH)
        environments = (data or {}).get("environments", []) if isinstance(data, dict) else []
        options: list[dict[str, str]] = []
        selected_by_portal: dict[str, str] = {}
        for env in environments:
            env_id = env.get("environmentId")
            if not env_id:
                continue
            if env.get("selectedPartnerId"):
                selected_by_portal[env_id] = str(env["selectedPartnerId"])
            for partner in env.get("partners") or []:
                partner_id = partner.get("partnerId")
                if partner_id:
                    options.append(
                        {
                            "environment_id": env_id,
                            "partner_id": str(partner_id),
                            "partner_name": partner.get("partnerName") or "",
                        }
                    )
        self.environment_options = options
        _LOGGER.debug(
            "Výběr prostředí: dostupná prostředí=%s, kombinací prostředí/partner=%d.",
            sorted({o["environment_id"] for o in options}),
            len(options),
        )
        if not options:
            raise CezUnexpectedLoginPageError(
                "Portál vyžaduje výběr prostředí, ale nenabídl žádného partnera."
            )

        choice = self._choose_environment(options, selected_by_portal)
        env_id, partner_id = choice["environment_id"], choice["partner_id"]
        _LOGGER.debug("Vybírám prostředí portálu %s.", env_id)
        await self._post_select_environment(session, env_id, partner_id)
        self._portal_environment = (env_id, partner_id)

    def _choose_environment(
        self, options: list[dict[str, str]], selected_by_portal: dict[str, str]
    ) -> dict[str, str]:
        """Předvolba z config entry, jinak prostředí dle _ENVIRONMENT_PRIORITY."""
        if self._portal_environment:
            env_id, partner_id = self._portal_environment
            for option in options:
                if option["environment_id"] == env_id and option["partner_id"] == partner_id:
                    return option
            _LOGGER.warning(
                "Uložené prostředí portálu %s už není dostupné, vybírám výchozí.", env_id
            )
            self.preferred_environment_missing = True

        def rank(option: dict[str, str]) -> tuple[int, int]:
            env_id = option["environment_id"]
            env_rank = (
                _ENVIRONMENT_PRIORITY.index(env_id)
                if env_id in _ENVIRONMENT_PRIORITY
                else len(_ENVIRONMENT_PRIORITY)
            )
            # Partner, kterého má portál u prostředí předvybraného, má přednost.
            partner_rank = 0 if selected_by_portal.get(env_id) == option["partner_id"] else 1
            return env_rank, partner_rank

        return min(options, key=rank)

    @property
    def portal_environment(self) -> tuple[str, str] | None:
        """Aktuálně vybrané (environmentId, partnerId), pokud portál výběr vyžaduje."""
        return self._portal_environment

    async def select_environment(self, environment_id: str, partner_id: str) -> None:
        """Přepne prostředí portálu v rámci existující session (config flow)."""
        if (environment_id, partner_id) == self._portal_environment:
            return
        async with aiohttp.ClientSession(
            cookie_jar=self._auth_cookies, timeout=REQUEST_TIMEOUT
        ) as session:
            await self._post_select_environment(session, environment_id, partner_id)
        self._portal_environment = (environment_id, partner_id)
        self.preferred_environment_missing = False

    async def find_environment_for_supply_point(
        self, uid: str, ean: str
    ) -> tuple[str, str] | None:
        """Najde prostředí portálu, ve kterém je vidět dané odběrné místo.

        Začne aktuálně vybraným prostředím (nejčastější případ, nic se
        nepřepíná). Pokud se nenajde nikde, vrátí None a klient zůstane
        v původně vybraném prostředí.
        """
        original = self._portal_environment
        candidates = [
            (o["environment_id"], o["partner_id"]) for o in self.environment_options
        ]
        if original in candidates:
            candidates.remove(original)
            candidates.insert(0, original)
        for environment in candidates:
            try:
                await self.select_environment(*environment)
                points = extract_supply_points(await self.get_supply_points())
            except CezApiError as err:
                _LOGGER.debug("Prostředí %s nejde prohledat: %s", environment[0], err)
                continue
            if any(
                (uid and p.get("uid") == uid) or (ean and p.get("ean") == ean)
                for p in points
            ):
                _LOGGER.debug("Odběrné místo nalezeno v prostředí %s.", environment[0])
                return environment
        if original and original != self._portal_environment:
            await self.select_environment(*original)
        return None

    # ------------------------------------------------------------------
    # Přihlášení (MEPAS/AWS Gateway - appka Proud, hodinová data)
    # ------------------------------------------------------------------

    async def login_mepas(self) -> None:
        """Získá OIDC accessToken pro AWS Gateway (/pnd/data, /pnd/status).

        Na rozdíl od portálového login() NEJDE o znovupoužití stejné CAS
        session - appka Proud dělá pro MEPAS úplně samostatné, plnohodnotné
        přihlášení vlastním OAuth2/PKCE tokem:

          1) GET /cas/oidc/authorize (bez cookies) -> redirect na /cas/login
          2) GET/POST /cas/login (standardní CAS login formulář)
          3) redirect s 'ticket' -> .../oauth2.0/callbackAuthorize
          4) redirect zpět na /cas/oidc/authorize (teď už s TGC cookie)
          5) redirect na cda://validation/?code=...
          6) výměna code za accessToken na /cas/oidc/accessToken

        Ověřeno zachyceným provozem reálné appky (mitmproxy) - nejde o
        odhad z dekompilace, endpoint i pořadí kroků jsou potvrzené.
        """
        if not self.has_portal_login:
            raise CezInvalidCredentialsError(
                "MEPAS: chybí jméno a heslo i platný refresh token - "
                "je nutné se znovu přihlásit v prohlížeči."
            )
        _LOGGER.debug("Přihlašuji se do MEPAS (AWS Gateway)...")

        verifier, challenge = _make_pkce_pair()
        state = secrets.token_hex(32)

        authorize_url = (
            f"{CAS_BASE_URL}/oidc/authorize"
            f"?client_id={MEPAS_CLIENT_ID}"
            f"&response_type=code"
            f"&state={state}"
            f"&code_challenge_method=S256"
            f"&code_challenge={challenge}"
            f"&redirect_uri={urllib.parse.quote(MEPAS_LOGIN_REDIRECT_URI, safe='')}"
            f"&scope={MEPAS_SCOPE}"
        )

        async with aiohttp.ClientSession(
            cookie_jar=aiohttp.CookieJar(), timeout=REQUEST_TIMEOUT
        ) as s:
            async with s.get(authorize_url, allow_redirects=False) as resp:
                if resp.status not in (301, 302, 303, 307, 308):
                    raise CezAuthError(
                        f"MEPAS authorize neočekávaný HTTP {resp.status}"
                    )
                login_url = resp.headers.get("Location", "")

            if "/cas/login" not in login_url:
                raise CezAuthError(f"MEPAS: neočekávaný redirect na {login_url!r}")

            async with s.get(login_url) as resp:
                html = await resp.text()
            soup = BeautifulSoup(html, "html.parser")
            execution_input = soup.find("input", {"name": "execution"})
            if not execution_input:
                raise CezAuthError("MEPAS login: execution token nenalezen.")
            execution = execution_input.get("value", "")

            async with s.post(
                login_url,
                data={
                    "username": self._username,
                    "password": self._password,
                    "execution": execution,
                    "_eventId": "submit",
                    "geolocation": "",
                },
                allow_redirects=False,
            ) as resp:
                if resp.status not in (301, 302, 303, 307, 308):
                    text = await resp.text()
                    if not _is_login_form(text):
                        _log_unexpected_page("MEPAS login POST", str(resp.url), resp.status, text)
                    raise CezAuthError(
                        f"MEPAS přihlášení selhalo, HTTP {resp.status}: "
                        f"{text[:200]!r}"
                    )
                next_url = resp.headers.get("Location", "")

            # Následuj řetěz přesměrování (ticket -> zpět na oidc/authorize),
            # dokud nedostaneme přesměrování na cda://validation/?code=...
            for _ in range(5):
                if next_url.startswith("cda://"):
                    break
                async with s.get(next_url, allow_redirects=False) as resp:
                    if resp.status not in (301, 302, 303, 307, 308):
                        text = await resp.text()
                        raise CezAuthError(
                            f"MEPAS: neočekávaný krok, HTTP {resp.status}: "
                            f"{text[:200]!r}"
                        )
                    next_url = resp.headers.get("Location", "")

            if not next_url.startswith("cda://"):
                raise CezAuthError(
                    f"MEPAS: nedošli jsme k přesměrování s kódem. "
                    f"Poslední URL: {next_url!r}"
                )

            parsed = urllib.parse.urlparse(next_url)
            query = urllib.parse.parse_qs(parsed.query)
            code = query.get("code", [None])[0]
            if not code:
                raise CezAuthError(
                    f"V přesměrování nebyl nalezen 'code'. Location: {next_url!r}"
                )

            body = urllib.parse.urlencode(
                {
                    "scope": MEPAS_SCOPE,
                    "client_id": MEPAS_CLIENT_ID,
                    "grant_type": "authorization_code",
                    "code": code,
                    "code_verifier": verifier,
                    "redirect_uri": MEPAS_LOGIN_REDIRECT_URI,
                }
            )
            async with s.post(
                MEPAS_TOKEN_URL,
                data=body,
                headers={"Content-Type": "application/x-www-form-urlencoded"},
            ) as resp:
                data = await self._read_json_response(resp, MEPAS_TOKEN_URL)

        self._apply_token_response(data)
        _LOGGER.debug("MEPAS přihlášení OK.")

    def _apply_token_response(self, data: Any) -> None:
        """Uloží tokeny z odpovědi token endpointu (oba tvary klíčů).

        Do chybových hlášek a logu jdou jen názvy klíčů, nikdy hodnoty.
        """
        if not isinstance(data, dict):
            raise CezAuthError("MEPAS token endpoint nevrátil JSON objekt.")
        body = data.get("data") if isinstance(data.get("data"), dict) else data
        access = body.get("accessToken") or body.get("access_token")
        if not access:
            raise CezAuthError(
                f"MEPAS token endpoint nevrátil accessToken (klíče: {sorted(body)})."
            )
        self._mepas_access_token = access
        self._mepas_id_token = body.get("idToken") or body.get("id_token") or self._mepas_id_token

        expires_in = body.get("expiresIn") or body.get("expires_in")
        exp_claim = decode_jwt_claims(access).get("exp")
        if expires_in:
            try:
                self._mepas_token_expires_at = time.time() + float(expires_in)
            except (TypeError, ValueError):
                self._mepas_token_expires_at = None
        elif isinstance(exp_claim, (int, float)):
            self._mepas_token_expires_at = float(exp_claim)
        else:
            self._mepas_token_expires_at = None

        refresh = body.get("refreshToken") or body.get("refresh_token")
        if refresh and refresh != self._mepas_refresh_token:
            self._mepas_refresh_token = refresh
            if self._on_refresh_token is not None:
                self._on_refresh_token(refresh)
        _LOGGER.debug(
            "MEPAS tokeny: refresh=%s, id_token=%s, expires_in=%s",
            bool(refresh),
            bool(self._mepas_id_token),
            expires_in,
        )

    async def _post_token_request(self, form: dict[str, str]) -> tuple[int, Any, str]:
        """POST na token endpoint. Vrací (HTTP status, JSON nebo None, text)."""
        async with aiohttp.ClientSession(timeout=REQUEST_TIMEOUT) as s:
            async with s.post(
                MEPAS_TOKEN_URL,
                data=urllib.parse.urlencode(form),
                headers={
                    "Content-Type": "application/x-www-form-urlencoded",
                    "Accept": "application/json",
                },
            ) as resp:
                text = await resp.text()
                status = resp.status
        try:
            data = json.loads(text) if text.strip() else None
        except json.JSONDecodeError:
            data = None
        return status, data, text

    @staticmethod
    def _token_error(data: Any, text: str) -> str:
        if isinstance(data, dict):
            return str(
                data.get("error_description") or data.get("message") or data.get("error") or ""
            )[:100]
        return text[:100]

    @staticmethod
    def _token_rejected(status: int, data: Any) -> bool:
        """Odmítnutý kód/refresh token. CAS mepas.cez.cz na neplatný nebo
        vypršelý kód odpovídá HTTP 500 s message=INVALID_TICKET (ověřeno),
        ne standardním 400 invalid_grant - bereme obojí."""
        if status in (400, 401):
            return True
        return (
            status == 500
            and isinstance(data, dict)
            and "INVALID_TICKET" in str(data.get("message", ""))
        )

    async def exchange_mepas_code(self, code: str, code_verifier: str, scope: str) -> None:
        """Vymění kód z přihlášení v prohlížeči za tokeny (PKCE, bez secretu)."""
        status, data, text = await self._post_token_request(
            {
                "scope": scope,
                "client_id": MEPAS_CLIENT_ID,
                "grant_type": "authorization_code",
                "code": code,
                "code_verifier": code_verifier,
                "redirect_uri": MEPAS_LOGIN_REDIRECT_URI,
            }
        )
        if self._token_rejected(status, data):
            raise CezAuthCodeError(
                f"Výměna kódu selhala (HTTP {status}, {self._token_error(data, text)})."
            )
        if status >= 400 or data is None:
            raise CezAuthError(f"MEPAS token endpoint vrátil HTTP {status}.")
        self._apply_token_response(data)

    async def refresh_mepas_token(self) -> None:
        """Obnoví access token refresh tokenem.

        Odmítnutý refresh token (vypršel, byl zneplatněn odhlášením nebo
        změnou hesla) = CezInvalidCredentialsError, aby HA nabídl reauth.
        """
        if not self._mepas_refresh_token:
            raise CezInvalidCredentialsError("MEPAS: chybí refresh token.")
        status, data, text = await self._post_token_request(
            {
                "client_id": MEPAS_CLIENT_ID,
                "grant_type": "refresh_token",
                "refresh_token": self._mepas_refresh_token,
            }
        )
        if self._token_rejected(status, data):
            raise CezInvalidCredentialsError(
                f"ČEZ odmítl refresh token (HTTP {status}, "
                f"{self._token_error(data, text)}) - je nutné se znovu přihlásit."
            )
        if status >= 400 or data is None:
            raise CezAuthError(f"MEPAS obnova tokenu: HTTP {status}.")
        self._apply_token_response(data)
        _LOGGER.debug("MEPAS access token obnoven refresh tokenem.")

    def _mepas_token_valid(self) -> bool:
        if not self._mepas_access_token:
            return False
        if self._mepas_token_expires_at is None:
            # Neznámá platnost - spoléháme na 401/403 v _mepas_request.
            return True
        return time.time() < self._mepas_token_expires_at - MEPAS_TOKEN_EXPIRY_MARGIN_SECONDS

    async def ensure_mepas_token(self) -> None:
        """Zajistí platný MEPAS access token (refresh token, jinak heslo)."""
        if self._mepas_token_valid():
            return
        if self._mepas_refresh_token:
            try:
                await self.refresh_mepas_token()
                return
            except CezInvalidCredentialsError:
                self._mepas_refresh_token = None
                if not self.has_portal_login:
                    raise
                _LOGGER.debug("Refresh token odmítnut, přihlašuji se heslem.")
        await self.login_mepas()

    async def get_mepas_userinfo(self) -> dict[str, Any]:
        """Profil uživatele z CAS (claims), best-effort pro config flow."""
        await self.ensure_mepas_token()
        async with aiohttp.ClientSession(timeout=REQUEST_TIMEOUT) as s:
            async with s.get(
                MEPAS_USERINFO_URL,
                headers={"Authorization": f"Bearer {self._mepas_access_token}"},
            ) as resp:
                data = await self._read_json_response(resp, MEPAS_USERINFO_URL)
        return data if isinstance(data, dict) else {}

    def _mepas_headers(self, *, is_post: bool = False) -> dict[str, str]:
        headers = {
            "authorization": self._mepas_access_token or "",
            "appversion": APP_VERSION,
            "buildnumber": APP_BUILD_NUMBER,
            "installationid": self._mepas_installation_id,
        }
        if is_post:
            # Appka posílá u POST/PUT navíc apicalluid (viz dekompilovaný
            # interceptor - generateUUIDwithoutHash(32)); server to podle
            # všeho jen loguje pro trasování, ale posíláme to shodně.
            headers["apicalluid"] = "".join(
                secrets.choice(
                    "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789"
                )
                for _ in range(32)
            )
            headers["Content-Type"] = "application/json"
        return headers

    async def _mepas_request(
        self, method: str, path: str, json_body: dict | None = None
    ) -> Any:
        """GET/POST na AWS Gateway s automatickým obnovením MEPAS tokenu."""
        url = f"{AWS_API_GATEWAY_STATIC_URL}/{path}"

        last_status: int | None = None
        last_body: str = ""

        for attempt in range(LOGIN_RETRIES):
            await self.ensure_mepas_token()

            headers = self._mepas_headers(is_post=(method == "POST"))
            async with aiohttp.ClientSession(timeout=REQUEST_TIMEOUT) as s:
                if method == "GET":
                    async with s.get(url, headers=headers) as resp:
                        text = await resp.text()
                        status = resp.status
                else:
                    async with s.post(url, headers=headers, json=json_body or {}) as resp:
                        text = await resp.text()
                        status = resp.status

            if status in (401, 403):
                # DŮLEŽITÉ: uchováváme tělo odpovědi, protože 403 nemusí
                # znamenat jen expirovaný token - AWS Gateway/appka Proud ho
                # vrací i pro platný token, když daný partner/EAN vůbec
                # nemá povolený/aktivovaný dálkový odečet (AMM) - to se bez
                # zalogování těla odpovědi nedá odlišit od skutečně
                # expirovaného tokenu (viz issue #24).
                last_status, last_body = status, text
                _LOGGER.debug(
                    "MEPAS token zřejmě expiroval nebo přístup zamítnut (HTTP %s), "
                    "obnovuji... (pokus %d): %s",
                    status,
                    attempt + 1,
                    text[:300],
                )
                self._mepas_access_token = None
                continue

            if status >= 400:
                raise CezApiError(f"HTTP {status} pro {url}: {text[:300]}")

            try:
                return json.loads(text)
            except json.JSONDecodeError as err:
                raise CezApiError(
                    f"Neplatná JSON odpověď z {url}: {text[:200]!r}"
                ) from err

        detail = f" Poslední odpověď HTTP {last_status}: {last_body[:300]!r}" if last_status else ""
        if last_status == 403:
            raise CezMepasForbiddenError(
                f"Nepodařilo se získat data z: {url} "
                f"(MEPAS/AWS Gateway odmítl přístup HTTP 403).{detail}"
            )
        raise CezApiError(
            f"Nepodařilo se získat data z: {url} (MEPAS auth selhává opakovaně).{detail}"
        )

    # ------------------------------------------------------------------
    # Interní GET / POST s retry a obnovou tokenu (portál)
    # ------------------------------------------------------------------

    async def _auth_get(self, path: str) -> Any:
        return await self._request_with_retry(authenticated=True, method="GET", path=path)

    async def _auth_post(self, path: str, json: dict | None = None) -> Any:
        return await self._request_with_retry(authenticated=True, method="POST", path=path, json=json)

    async def _anon_post(self, path: str, json: dict | None = None) -> Any:
        return await self._request_with_retry(authenticated=False, method="POST", path=path, json=json)

    async def _read_json_response(self, resp: aiohttp.ClientResponse, url: str) -> Any:
        """Načte JSON odpověď a převede nevalidní tělo na čitelnou API chybu."""
        text = await resp.text()
        _LOGGER.debug(
            "ČEZ API odpověď: endpoint=%s HTTP=%d content_type=%s body_chars=%d redirects=%d",
            _safe_endpoint(str(resp.url)),
            resp.status,
            resp.headers.get("Content-Type", "neznámý"),
            len(text),
            len(resp.history),
        )
        if resp.status == 400 and any(m in text for m in _UID_REJECTED_MARKERS):
            raise CezSupplyPointUidRejectedError(
                f"HTTP 400 pro {_safe_endpoint(url)}: portál nezná UID odběrného "
                f"místa (ZDIP-360): {text[:200]}"
            )
        if resp.status >= 400:
            raise CezApiError(f"HTTP {resp.status} pro {url}: {text[:200] or 'prázdná odpověď'}")
        content_type = resp.headers.get("Content-Type", "neznámý")
        if not text.strip():
            self._log_invalid_json_response(resp, text)
            raise _InvalidJsonResponse(
                url, resp.status, content_type, "prázdná odpověď", empty_body=True
            )
        try:
            return json.loads(text)
        except json.JSONDecodeError as err:
            preview = text[:200].replace("\n", " ")
            self._log_invalid_json_response(resp, text)
            raise _InvalidJsonResponse(url, resp.status, content_type, preview) from err

    @staticmethod
    def _log_invalid_json_response(resp: aiohttp.ClientResponse, text: str) -> None:
        """Zaloguje bezpečnou strukturu neočekávané odpovědi pouze na DEBUG."""
        diagnostics = _response_diagnostics(resp, len(text))
        if "text/html" in (resp.headers.get("Content-Type") or "").lower():
            page = _describe_page(str(resp.url), resp.status, text)
            for key in ("title", "headings", "_text_preview"):
                page.pop(key, None)
            for form in page["forms"]:
                form.pop("id", None)
                form.pop("action_path", None)
            diagnostics["html_structure"] = page
        _LOGGER.debug(
            "ČEZ API vrátil neplatnou JSON odpověď: %s",
            json.dumps(diagnostics, ensure_ascii=False),
        )

    async def _request_with_retry(
        self,
        authenticated: bool,
        method: str,
        path: str,
        json: dict | None = None,
    ) -> Any:
        url = f"{self._base_url}/{path}"
        if authenticated and not self.has_portal_login:
            raise CezApiError(
                "Portálová data nejsou při přihlášení v prohlížeči "
                "(Google/Apple) dostupná."
            )
        if not authenticated and self._anon_cookies is None:
            await self.login_anonymous()
        relogin = self.login if authenticated else self.login_anonymous
        for attempt in range(LOGIN_RETRIES):
            _LOGGER.debug(
                "ČEZ API požadavek: %s endpoint=%s pokus=%d/%d",
                method,
                _safe_endpoint(url),
                attempt + 1,
                LOGIN_RETRIES,
            )
            headers = {}
            if authenticated and self._api_token:
                headers["X-Request-Token"] = self._api_token
            elif not authenticated and self._anon_api_token:
                headers["X-Request-Token"] = self._anon_api_token

            cookies = self._auth_cookies if authenticated else self._anon_cookies

            try:
                async with aiohttp.ClientSession(cookie_jar=cookies, timeout=REQUEST_TIMEOUT) as s:
                    if method == "GET":
                        async with s.get(url, headers=headers) as resp:
                            raw = await self._read_json_response(resp, url)
                    else:
                        async with s.post(url, headers=headers, json=json or {}) as resp:
                            raw = await self._read_json_response(resp, url)
            except _InvalidJsonResponse as err:
                if authenticated and err.looks_like_portal_html and attempt < LOGIN_RETRIES - 1:
                    _LOGGER.debug(
                        "ČEZ vrátil HTML portál místo JSONu, obnovuji přihlášení... (pokus %d)",
                        attempt + 1,
                    )
                    await self.login()
                    continue
                raise

            # Zpracování odpovědi
            if isinstance(raw, dict) and "statusCode" in raw:
                status_code = raw["statusCode"]
                if status_code == 401:
                    _LOGGER.debug("Token expiroval, obnova... (pokus %d)", attempt + 1)
                    await relogin()
                    continue
                elif status_code == 200:
                    return raw.get("data", raw)
            else:
                return raw.get("data", raw) if isinstance(raw, dict) and "data" in raw else raw

        raise CezApiError(f"Nepodařilo se získat data z: {url}")

    # ------------------------------------------------------------------
    # Veřejné metody API
    # ------------------------------------------------------------------

    async def get_supply_points(self) -> dict:
        """Vrátí seznam odběrných míst."""
        try:
            return await self._auth_post(
                "vyhledani-om?path=/vyhledaniom/zakladniInfo/50/PREHLED_OM_CELEK",
                json={"nekontrolovatPrislusnostOM": False},
            )
        except _InvalidJsonResponse as err:
            # _request_with_retry už jednou znovu přihlásil; prázdné HTML
            # i potom = portál účtu data nevydá (issue #41).
            if err.looks_like_portal_html and err.empty_body:
                raise CezPortalNoDataAccessError(
                    "Přihlášení proběhlo, ale portál ČEZ Distribuce pro tento účet "
                    "nevrací žádná odběrná místa (prázdná odpověď)."
                ) from err
            raise

    async def resolve_supply_point_uid(self, ean: str) -> str | None:
        """Aktuální UID odběrného místa podle EAN v právě vybraném prostředí
        portálu (issue #43). Vrací None, pokud EAN chybí nebo shoda není
        jednoznačná (víc různých UID pro stejný EAN)."""
        uids = {
            str(p.get("uid"))
            for p in extract_supply_points(await self.get_supply_points())
            if ean and p.get("ean") == ean and p.get("uid")
        }
        if len(uids) != 1:
            _LOGGER.debug(
                "Dohledání UID podle EAN: nalezeno %d kandidátů, nepoužívám.",
                len(uids),
            )
            return None
        return uids.pop()

    async def get_supply_point_detail(self, uid: str) -> dict:
        """Vrátí detail odběrného místa."""
        return await self._auth_get(f"prehled-om?path=supply-point-detail/{uid}")

    async def get_readings(self, uid: str) -> dict:
        """Vrátí historii odečtů (VT, NT)."""
        return await self._auth_post(
            f"prehled-om?path=supply-point-detail/meter-reading-history/{uid}/false",
            json={},
        )

    async def get_signals(self, ean: str) -> dict:
        """Vrátí HDO signály (stav VT/NT, časy spínání)."""
        return await self._auth_get(f"prehled-om?path=supply-point-detail/signals/{ean}")

    async def get_outages(self, ean: str) -> dict:
        """Vrátí plánované odstávky pro daný EAN."""
        return await self._anon_post(
            "anonymous/vyhledani-odstavek?path=shutdown-search",
            json={"eans": [ean]},
        )

    # ------------------------------------------------------------------
    # PND portál (fallback, když MEPAS vrací 403)
    # ------------------------------------------------------------------

    async def get_pnd_portal_definition(self) -> dict:
        """Získá dostupné sady zařízení a elektroměry z PND UI."""
        if not self.has_portal_login:
            raise CezApiError(
                "Fallback PND portálu není dostupný bez přihlášení heslem."
            )
        url = f"{PND_PORTAL_BASE_URL}/external/dashboard/window/definition"
        return await self._pnd_request("GET", url, "definici")

    async def _pnd_login(self, session: aiohttp.ClientSession) -> None:
        """Přihlášení na PND stejně jako v prohlížeči: PND -> CAS -> zpět."""
        if (
            self._pnd_login_failed_at is not None
            and time.monotonic() - self._pnd_login_failed_at < PND_LOGIN_COOLDOWN
        ):
            # Neopakovat odmítnuté heslo pro každé okno dat (zámek účtu).
            raise CezApiError("Přihlášení na PND nedávno selhalo, zatím ho neopakuji.")

        pnd_host = urllib.parse.urlsplit(PND_PORTAL_BASE_URL).hostname
        async with session.get(f"{PND_PORTAL_BASE_URL}/external/dashboard/view") as resp:
            login_url = resp.url
            html = await resp.text()
        if login_url.host == pnd_host and resp.status == 200:
            return  # session je stále platná

        execution = BeautifulSoup(html, "html.parser").find("input", {"name": "execution"})
        if (
            login_url.scheme != "https"
            or login_url.host != "mepas.cez.cz"
            or execution is None
        ):
            raise CezApiError(
                f"PND login: neočekávaná stránka {login_url.host}{login_url.path}"
            )
        # POST na celou URL formuláře, včetně ?service=...
        async with session.post(
            login_url,
            data={
                "username": self._username,
                "password": self._password,
                "execution": execution.get("value", ""),
                "_eventId": "submit",
                "geolocation": "",
            },
        ) as resp:
            html = await resp.text()
            credentials_rejected = (
                resp.status in (200, 302)
                and resp.url.host == "mepas.cez.cz"
                and _is_login_form(html)
            )
            if resp.status != 200 or resp.url.host != pnd_host:
                if credentials_rejected:
                    self._pnd_login_failed_at = time.monotonic()
                raise CezApiError(
                    f"PND login selhal: HTTP {resp.status}, {resp.url.host}{resp.url.path}",
                    status_code=resp.status,
                )
        self._pnd_login_failed_at = None

    async def _pnd_request(
        self, method: str, url: str, what: str, body: dict | None = None
    ) -> dict:
        """JSON požadavek na PND; při neplatné session se jednou přihlásí."""
        if self._pnd_cookie_jar is None:
            self._pnd_cookie_jar = aiohttp.CookieJar(quote_cookie=False)
        async with aiohttp.ClientSession(
            cookie_jar=self._pnd_cookie_jar,
            timeout=REQUEST_TIMEOUT,
            requote_redirect_url=False,   # adresy CAS/OAuth neupravovat
        ) as session:
            for attempt in range(2):
                async with session.request(
                    method, url, json=body, allow_redirects=False
                ) as resp:
                    status = resp.status
                    text = await resp.text()
                if status == 200:
                    try:
                        data = json.loads(text)
                    except json.JSONDecodeError:
                        pass  # HTML = vypršelá session
                    else:
                        return data if isinstance(data, dict) else {}
                if attempt == 0:
                    self._pnd_cookie_jar.clear()
                    await self._pnd_login(session)
        raise CezApiError(
            f"HTTP {status} pro PND {what}: {text[:300]!r}", status_code=status
        )

    async def get_pnd_portal_profile(
        self,
        device_set_id: int | str,
        electrometer_id: int | str,
        date_from: datetime,
        date_to: datetime,
        *,
        production: bool = False,
    ) -> dict:
        """Stáhne 15min +A/-A profil přes stejný JSON endpoint jako PND UI."""
        if not self.has_portal_login:
            raise CezApiError(
                "Fallback PND portálu není dostupný bez přihlášení heslem."
            )
        url = f"{PND_PORTAL_BASE_URL}/external/data"
        body = {
            "format": "table",
            "idAssembly": (
                PND_ASSEMBLY_PROFILE_PRODUCTION
                if production
                else PND_ASSEMBLY_PROFILE_CONSUMPTION
            ),
            "idDeviceSet": int(device_set_id) if str(device_set_id).isdigit() else device_set_id,
            "intervalFrom": date_from.strftime("%d.%m.%Y %H:%M"),
            "intervalTo": date_to.strftime("%d.%m.%Y %H:%M"),
            "compareFrom": None,
            "opmId": None,
            "electrometerId": str(electrometer_id),
        }
        return await self._pnd_request("POST", url, "profil", body)

    # ------------------------------------------------------------------
    # Veřejné metody API (MEPAS/AWS Gateway - hodinová/15min spotřeba)
    # ------------------------------------------------------------------

    async def get_pnd_status(self, partner: str) -> Any:
        """Seznam dostupných measurement/assembly kódů pro partnera."""
        return await self._mepas_request("GET", f"pnd/status/{partner}")

    async def get_pnd_data(
        self,
        partner: str,
        ean: str,
        date_from: str,
        date_to: str,
        assembly_code: str,
    ) -> Any:
        """Časová řada spotřeby/výkonu z /pnd/data/{partner}.

        date_from/date_to jako ISO8601 s 'Z' (např. '2026-08-01T00:00:00.000Z').
        Rozsah date_to - date_from nesmí přesáhnout MAX_PND_INTERVAL_DAYS,
        jinak ČEZ vrátí HTTP 400.
        """
        return await self._mepas_request(
            "POST",
            f"pnd/data/{partner}",
            json_body={
                "assemblyCode": assembly_code,
                "ean": ean,
                "from": date_from,
                "to": date_to,
            },
        )
