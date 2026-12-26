"""
Moduł oficjalnego logowania Microsoft OAuth 2.0 (Device Code Flow) dla Minecraft: Java Edition.

Instrukcja uzyskania własnego CLIENT_ID (Microsoft Entra ID / Azure Portal):
1. Wejdź na https://portal.azure.com/ (zaloguj się kontem Microsoft).
2. Wyszukaj i otwórz "Microsoft Entra ID" (dawniej Azure Active Directory).
3. W menu po lewej przejdź do "App registrations" -> "New registration".
4. Ustaw:
   - Name: np. "MyLauncher"
   - Supported account types: "Accounts in any organizational directory and personal Microsoft accounts"
     (ważne: musi obsługiwać konta osobiste Microsoft!).
   - Redirect URI: możesz zostawić puste dla Device Code Flow.
5. Po utworzeniu aplikacji skopiuj wartość "Application (client) ID" i wklej ją poniżej
   do stałej CLIENT_ID.
6. W menu "Authentication" -> "Advanced settings" włącz:
   - "Allow public client flows" = Yes (Zapisz!).
7. Zapisz zmiany i uruchom launcher.

Pełny łańcuch autoryzacji:
  1. Microsoft OAuth 2.0 Device Code -> MS access_token + refresh_token
  2. Xbox Live (user.auth.xboxlive.com) -> XBL Token + user hash (uhs)
  3. XSTS (xsts.auth.xboxlive.com) -> XSTS Token
  4. Minecraft Services (api.minecraftservices.com/authentication/login_with_xbox) -> MC access_token
  5. Minecraft Profile (api.minecraftservices.com/minecraft/profile) -> nick + uuid
"""

from __future__ import annotations

import hashlib
import json
import re
import threading
import time
import uuid as uuid_lib
from dataclasses import dataclass, asdict
from pathlib import Path
from typing import Callable, Dict, Optional

import requests

from config import SESSION_FILE

# =====================================================================
# WAŻNE: Wklej tutaj swój Application (client) ID z Azure / Entra ID
# =====================================================================
CLIENT_ID = "TUTAJ_WKLEJ_CLIENT_ID"

MS_TENANT = "consumers"
MS_DEVICE_CODE_URL = f"https://login.microsoftonline.com/{MS_TENANT}/oauth2/v2.0/devicecode"
MS_TOKEN_URL = f"https://login.microsoftonline.com/{MS_TENANT}/oauth2/v2.0/token"
MS_SCOPE = "XboxLive.signin offline_access"

XBL_AUTH_URL = "https://user.auth.xboxlive.com/user/authenticate"
XSTS_AUTH_URL = "https://xsts.auth.xboxlive.com/xsts/authorize"
MC_LOGIN_URL = "https://api.minecraftservices.com/authentication/login_with_xbox"
MC_PROFILE_URL = "https://api.minecraftservices.com/minecraft/profile"

# Kody błędów XSTS zwracane przez Xbox Live
XSTS_ERROR_MESSAGES: Dict[int, str] = {
    2148916233: "To konto Microsoft nie ma utworzonego profilu Xbox. Zaloguj się raz na xbox.com, aby go utworzyć.",
    2148916235: "Usługa Xbox Live nie jest dostępna w Twoim kraju/regionie.",
    2148916236: "Konto wymaga weryfikacji dorosłego (Korea Południowa).",
    2148916237: "Konto wymaga weryfikacji dorosłego (Korea Południowa).",
    2148916238: "Konto należy do osoby niepełnoletniej — musi zostać dodane do rodziny Microsoft.",
}


class AuthError(Exception):
    """Błąd podczas procesu logowania lub odświeżania sesji."""


@dataclass
class MinecraftSession:
    """Reprezentacja zalogowanej sesji Minecraft (Microsoft lub offline / non-premium)."""

    username: str
    uuid: str
    access_token: str
    refresh_token: str
    expires_at: float  # timestamp UNIX wygaśnięcia access_tokenu MC
    is_offline: bool = False

    def is_expired(self, leeway_seconds: int = 300) -> bool:
        if self.is_offline:
            return False
        return time.time() >= (self.expires_at - leeway_seconds)

    def to_dict(self) -> Dict[str, object]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: Dict[str, object]) -> "MinecraftSession":
        return cls(
            username=str(data["username"]),
            uuid=str(data["uuid"]),
            access_token=str(data.get("access_token", "0")),
            refresh_token=str(data.get("refresh_token", "")),
            expires_at=float(data.get("expires_at", 0)),
            is_offline=bool(data.get("is_offline", False)),
        )


def generate_offline_uuid(username: str) -> str:
    """
    Generuje deterministyczny UUID v3 zgodny z algorytmem Minecrafta:
    UUID.nameUUIDFromBytes(("OfflinePlayer:" + username).getBytes(UTF_8))
    """
    raw = bytearray(hashlib.md5(f"OfflinePlayer:{username}".encode("utf-8")).digest())
    raw[6] = (raw[6] & 0x0F) | 0x30  # wersja 3
    raw[8] = (raw[8] & 0x3F) | 0x80  # wariant RFC 4122
    return str(uuid_lib.UUID(bytes=bytes(raw))).replace("-", "")


def validate_offline_username(username: str) -> str:
    """Waliduje nick gracza dla konta non-premium (3-16 znaków: litery, cyfry, podkreślenie)."""
    cleaned = username.strip()
    if not cleaned:
        raise AuthError("Podaj nick gracza.")
    if not re.fullmatch(r"[A-Za-z0-9_]{3,16}", cleaned):
        raise AuthError(
            "Nick musi mieć od 3 do 16 znaków i zawierać wyłącznie litery (A-Z), cyfry (0-9) lub znak '_'."
        )
    return cleaned


@dataclass
class DeviceCodeResponse:
    """Dane wyświetlane użytkownikowi podczas Device Code Flow."""

    user_code: str
    device_code: str
    verification_uri: str
    expires_in: int
    interval: int
    message: str


class MicrosoftAuthManager:
    """Zarządza całym łańcuchem autoryzacji Microsoft -> Xbox -> Minecraft oraz zapisem sesji."""

    def __init__(
        self,
        client_id: str = CLIENT_ID,
        session_file: Path = SESSION_FILE,
        timeout: int = 20,
    ) -> None:
        self.client_id = client_id
        self.session_file = Path(session_file)
        self.timeout = timeout
        self.session: Optional[MinecraftSession] = None
        self.load_session()

    def _ensure_client_id(self) -> None:
        if not self.client_id or self.client_id == "TUTAJ_WKLEJ_CLIENT_ID":
            raise AuthError(
                "Brak skonfigurowanego CLIENT_ID w pliku auth.py.\n"
                "Zarejestruj aplikację w Azure / Microsoft Entra ID (instrukcja na górze auth.py) "
                "i wklej swój Application (client) ID do stałej CLIENT_ID."
            )

    # ------------------------------------------------------------------
    # Zapis / odczyt / wylogowanie
    # ------------------------------------------------------------------

    def load_session(self) -> Optional[MinecraftSession]:
        """Wczytuje zapisaną sesję z pliku lokalnego."""
        if not self.session_file.exists():
            self.session = None
            return None
        try:
            with self.session_file.open("r", encoding="utf-8") as fh:
                data = json.load(fh)
            if isinstance(data, dict) and data.get("username") and (
                data.get("is_offline") or data.get("refresh_token")
            ):
                self.session = MinecraftSession.from_dict(data)
            else:
                self.session = None
        except (OSError, ValueError, KeyError):
            self.session = None
        return self.session

    def save_session(self, session: MinecraftSession) -> None:
        """Zapisuje sesję lokalnie do pliku session.json."""
        self.session = session
        self.session_file.parent.mkdir(parents=True, exist_ok=True)
        with self.session_file.open("w", encoding="utf-8") as fh:
            json.dump(session.to_dict(), fh, indent=2, ensure_ascii=False)

    def logout(self) -> None:
        """Wylogowuje użytkownika i usuwa lokalny plik sesji."""
        self.session = None
        try:
            if self.session_file.exists():
                self.session_file.unlink()
        except OSError:
            pass

    def is_logged_in(self) -> bool:
        return self.session is not None

    # ------------------------------------------------------------------
    # Krok 1: Microsoft OAuth 2.0 Device Code Flow
    # ------------------------------------------------------------------

    def request_device_code(self) -> DeviceCodeResponse:
        """Rozpoczyna Device Code Flow i zwraca kod oraz URL do wpisania w przeglądarce."""
        self._ensure_client_id()
        try:
            resp = requests.post(
                MS_DEVICE_CODE_URL,
                data={
                    "client_id": self.client_id,
                    "scope": MS_SCOPE,
                },
                timeout=self.timeout,
            )
        except requests.RequestException as exc:
            raise AuthError(f"Brak połączenia z serwerem Microsoft OAuth: {exc}") from exc

        if resp.status_code != 200:
            raise AuthError(f"Nie udało się uzyskać kodu urządzenia (HTTP {resp.status_code}): {resp.text}")

        data = resp.json()
        return DeviceCodeResponse(
            user_code=data["user_code"],
            device_code=data["device_code"],
            verification_uri=data.get("verification_uri", "https://microsoft.com/link"),
            expires_in=int(data.get("expires_in", 900)),
            interval=max(1, int(data.get("interval", 5))),
            message=data.get("message", ""),
        )

    def poll_device_token(
        self,
        device_code: DeviceCodeResponse,
        cancel_event: Optional[threading.Event] = None,
        status_callback: Optional[Callable[[str], None]] = None,
    ) -> Dict[str, object]:
        """
        Odpytuje serwer Microsoftu aż użytkownik autoryzuje urządzenie w przeglądarce,
        czas wygaśnie lub operacja zostanie anulowana.
        """
        deadline = time.time() + device_code.expires_in
        interval = device_code.interval

        while time.time() < deadline:
            if cancel_event and cancel_event.is_set():
                raise AuthError("Logowanie zostało anulowane.")

            try:
                resp = requests.post(
                    MS_TOKEN_URL,
                    data={
                        "grant_type": "urn:ietf:params:oauth:grant-type:device_code",
                        "client_id": self.client_id,
                        "device_code": device_code.device_code,
                    },
                    timeout=self.timeout,
                )
            except requests.RequestException as exc:
                raise AuthError(f"Błąd sieci podczas oczekiwania na autoryzację: {exc}") from exc

            payload = resp.json() if resp.content else {}

            if resp.status_code == 200 and "access_token" in payload:
                return payload

            error = payload.get("error", "")
            if error == "authorization_pending":
                if status_callback:
                    status_callback("Oczekiwanie na potwierdzenie w przeglądarce...")
                time.sleep(interval)
                continue
            if error == "slow_down":
                interval += 5
                time.sleep(interval)
                continue
            if error == "authorization_declined":
                raise AuthError("Odrzucono autoryzację w przeglądarce.")
            if error == "expired_token":
                raise AuthError("Kod urządzenia wygasł. Spróbuj zalogować się ponownie.")

            desc = payload.get("error_description") or resp.text
            raise AuthError(f"Błąd Microsoft OAuth ({error}): {desc}")

        raise AuthError("Upłynął czas oczekiwania na autoryzację w przeglądarce.")

    def refresh_ms_token(self, refresh_token: str) -> Dict[str, object]:
        """Odświeża token Microsoft za pomocą refresh_token."""
        self._ensure_client_id()
        try:
            resp = requests.post(
                MS_TOKEN_URL,
                data={
                    "client_id": self.client_id,
                    "scope": MS_SCOPE,
                    "grant_type": "refresh_token",
                    "refresh_token": refresh_token,
                },
                timeout=self.timeout,
            )
        except requests.RequestException as exc:
            raise AuthError(f"Brak połączenia podczas odświeżania tokenu: {exc}") from exc

        if resp.status_code != 200:
            raise AuthError(
                f"Nie udało się odświeżyć tokenu Microsoft (HTTP {resp.status_code}). "
                "Zaloguj się ponownie."
            )
        return resp.json()

    # ------------------------------------------------------------------
    # Krok 2–5: Xbox Live -> XSTS -> Minecraft -> Profil
    # ------------------------------------------------------------------

    def _authenticate_xbox_live(self, ms_access_token: str) -> tuple[str, str]:
        """Wymienia access_token Microsoft na XBL Token i user hash (uhs)."""
        payload = {
            "Properties": {
                "AuthMethod": "RPS",
                "SiteName": "user.auth.xboxlive.com",
                "RpsTicket": f"d={ms_access_token}",
            },
            "RelyingParty": "http://auth.xboxlive.com",
            "TokenType": "JWT",
        }
        try:
            resp = requests.post(
                XBL_AUTH_URL,
                json=payload,
                headers={"Content-Type": "application/json", "Accept": "application/json"},
                timeout=self.timeout,
            )
        except requests.RequestException as exc:
            raise AuthError(f"Błąd połączenia z Xbox Live: {exc}") from exc

        if resp.status_code != 200:
            raise AuthError(f"Autoryzacja Xbox Live nie powiodła się (HTTP {resp.status_code}): {resp.text}")

        data = resp.json()
        xbl_token = data["Token"]
        uhs = data["DisplayClaims"]["xui"][0]["uhs"]
        return xbl_token, uhs

    def _authenticate_xsts(self, xbl_token: str) -> tuple[str, str]:
        """Wymienia XBL Token na XSTS Token."""
        payload = {
            "Properties": {
                "SandboxId": "RETAIL",
                "UserTokens": [xbl_token],
            },
            "RelyingParty": "rp://api.minecraftservices.com/",
            "TokenType": "JWT",
        }
        try:
            resp = requests.post(
                XSTS_AUTH_URL,
                json=payload,
                headers={"Content-Type": "application/json", "Accept": "application/json"},
                timeout=self.timeout,
            )
        except requests.RequestException as exc:
            raise AuthError(f"Błąd połączenia z XSTS: {exc}") from exc

        if resp.status_code != 200:
            try:
                err_data = resp.json()
                xerr = int(err_data.get("XErr", 0))
            except (ValueError, TypeError):
                xerr = 0
            friendly = XSTS_ERROR_MESSAGES.get(xerr)
            if friendly:
                raise AuthError(friendly)
            raise AuthError(f"Autoryzacja XSTS nie powiodła się (HTTP {resp.status_code}): {resp.text}")

        data = resp.json()
        xsts_token = data["Token"]
        uhs = data["DisplayClaims"]["xui"][0]["uhs"]
        return xsts_token, uhs

    def _authenticate_minecraft(self, uhs: str, xsts_token: str) -> tuple[str, int]:
        """Wymienia XSTS Token na access_token Minecraft Services."""
        payload = {"identityToken": f"XBL3.0 x={uhs};{xsts_token}"}
        try:
            resp = requests.post(
                MC_LOGIN_URL,
                json=payload,
                headers={"Content-Type": "application/json", "Accept": "application/json"},
                timeout=self.timeout,
            )
        except requests.RequestException as exc:
            raise AuthError(f"Błąd połączenia z Minecraft Services: {exc}") from exc

        if resp.status_code != 200:
            raise AuthError(
                f"Logowanie do Minecraft Services nie powiodło się (HTTP {resp.status_code}): {resp.text}"
            )

        data = resp.json()
        mc_token = data["access_token"]
        expires_in = int(data.get("expires_in", 86400))
        return mc_token, expires_in

    def _fetch_minecraft_profile(self, mc_token: str) -> tuple[str, str]:
        """Pobiera nick (name) i UUID profilu Minecraft."""
        try:
            resp = requests.get(
                MC_PROFILE_URL,
                headers={"Authorization": f"Bearer {mc_token}"},
                timeout=self.timeout,
            )
        except requests.RequestException as exc:
            raise AuthError(f"Błąd pobierania profilu Minecraft: {exc}") from exc

        if resp.status_code == 404:
            raise AuthError(
                "To konto Microsoft nie posiada zakupionej gry Minecraft: Java Edition "
                "(nie znaleziono profilu)."
            )
        if resp.status_code != 200:
            raise AuthError(
                f"Nie udało się pobrać profilu Minecraft (HTTP {resp.status_code}): {resp.text}"
            )

        data = resp.json()
        return data["name"], data["id"]

    def _complete_login_from_ms_tokens(
        self,
        ms_tokens: Dict[str, object],
        status_callback: Optional[Callable[[str], None]] = None,
    ) -> MinecraftSession:
        """Wykonuje pełny łańcuch: XBL -> XSTS -> Minecraft -> Profil i zapisuje sesję."""
        ms_access_token = str(ms_tokens["access_token"])
        ms_refresh_token = str(ms_tokens.get("refresh_token", ""))

        if status_callback:
            status_callback("Autoryzacja w usłudze Xbox Live...")
        xbl_token, _ = self._authenticate_xbox_live(ms_access_token)

        if status_callback:
            status_callback("Pobieranie tokenu XSTS...")
        xsts_token, uhs = self._authenticate_xsts(xbl_token)

        if status_callback:
            status_callback("Logowanie do Minecraft Services...")
        mc_token, expires_in = self._authenticate_minecraft(uhs, xsts_token)

        if status_callback:
            status_callback("Pobieranie profilu gracza...")
        username, uuid = self._fetch_minecraft_profile(mc_token)

        session = MinecraftSession(
            username=username,
            uuid=uuid,
            access_token=mc_token,
            refresh_token=ms_refresh_token,
            expires_at=time.time() + expires_in,
        )
        self.save_session(session)
        return session

    def login_with_device_code(
        self,
        on_code: Callable[[DeviceCodeResponse], None],
        cancel_event: Optional[threading.Event] = None,
        status_callback: Optional[Callable[[str], None]] = None,
    ) -> MinecraftSession:
        """
        Pełny przepływ logowania Device Code Flow.
        1. Pobiera kod urządzenia i wywołuje `on_code`, aby GUI mogło go wyświetlić.
        2. Czeka na potwierdzenie w przeglądarce.
        3. Przeprowadza pełny łańcuch autoryzacji do profilu Minecraft.
        """
        if status_callback:
            status_callback("Pobieranie kodu logowania Microsoft...")
        device_code = self.request_device_code()
        on_code(device_code)

        ms_tokens = self.poll_device_token(
            device_code,
            cancel_event=cancel_event,
            status_callback=status_callback,
        )
        return self._complete_login_from_ms_tokens(ms_tokens, status_callback=status_callback)

    def login_offline(self, username: str) -> MinecraftSession:
        """
        Logowanie na konto offline (non-premium) z własnym nickiem
        i deterministycznym UUID v3.
        """
        valid_nick = validate_offline_username(username)
        session = MinecraftSession(
            username=valid_nick,
            uuid=generate_offline_uuid(valid_nick),
            access_token="0",
            refresh_token="",
            expires_at=0.0,
            is_offline=True,
        )
        self.save_session(session)
        return session

    def ensure_valid_session(
        self,
        status_callback: Optional[Callable[[str], None]] = None,
    ) -> MinecraftSession:
        """
        Zwraca ważną sesję Minecraft. Dla kont offline nie wymaga odświeżania.
        Dla kont Microsoft automatycznie odświeża token przy użyciu refresh_tokenu.
        """
        if not self.session:
            raise AuthError("Nie jesteś zalogowany. Zaloguj się kontem Microsoft lub non-premium.")

        if self.session.is_offline:
            return self.session

        if not self.session.is_expired():
            return self.session

        if not self.session.refresh_token:
            self.logout()
            raise AuthError("Sesja wygasła i brak refresh_tokenu. Zaloguj się ponownie.")

        if status_callback:
            status_callback("Odświeżanie sesji Microsoft...")
        ms_tokens = self.refresh_ms_token(self.session.refresh_token)
        # Jeśli serwer nie zwrócił nowego refresh_tokenu, zachowaj poprzedni
        if not ms_tokens.get("refresh_token"):
            ms_tokens["refresh_token"] = self.session.refresh_token
        return self._complete_login_from_ms_tokens(ms_tokens, status_callback=status_callback)
