"""
MoneyForward ME API client.

OAuth2 authorization_code flow:
  1. Run with --auth to open the authorization URL in your browser.
  2. Paste the redirect URL (containing ?code=...) back when prompted.
  3. Tokens are saved to .mf_tokens.json and refreshed automatically.

Required env vars (or .env file):
  MF_CLIENT_ID     - OAuth2 client ID
  MF_CLIENT_SECRET - OAuth2 client secret
  MF_REDIRECT_URI  - Registered redirect URI (e.g. urn:ietf:wg:oauth:2.0:oob)
"""

import json
import os
import sys
import time
import webbrowser
from pathlib import Path
from urllib.parse import urlencode, urlparse, parse_qs

import requests
from dotenv import load_dotenv

load_dotenv()

# ---------------------------------------------------------------------------
# Configuration
# ---------------------------------------------------------------------------

BASE_URL = "https://moneyforward.com"
AUTH_URL = f"{BASE_URL}/oauth/authorize"
TOKEN_URL = f"{BASE_URL}/oauth/token"
API_BASE = f"{BASE_URL}/api/v1"

TOKEN_FILE = Path(".mf_tokens.json")

CLIENT_ID = os.environ.get("MF_CLIENT_ID", "")
CLIENT_SECRET = os.environ.get("MF_CLIENT_SECRET", "")
REDIRECT_URI = os.environ.get("MF_REDIRECT_URI", "urn:ietf:wg:oauth:2.0:oob")


# ---------------------------------------------------------------------------
# Token management
# ---------------------------------------------------------------------------

def _load_tokens() -> dict:
    if TOKEN_FILE.exists():
        return json.loads(TOKEN_FILE.read_text())
    return {}


def _save_tokens(tokens: dict) -> None:
    TOKEN_FILE.write_text(json.dumps(tokens, indent=2))
    TOKEN_FILE.chmod(0o600)


def _token_expired(tokens: dict) -> bool:
    expires_at = tokens.get("expires_at", 0)
    return time.time() >= expires_at - 60  # refresh 60s early


def authorize() -> None:
    """Step 1 & 2: Interactive OAuth2 authorization."""
    if not CLIENT_ID:
        sys.exit("MF_CLIENT_ID is not set.")

    params = {
        "client_id": CLIENT_ID,
        "redirect_uri": REDIRECT_URI,
        "response_type": "code",
        "scope": "accounts transactions",
    }
    url = f"{AUTH_URL}?{urlencode(params)}"
    print(f"Opening authorization URL:\n  {url}\n")
    webbrowser.open(url)

    redirected = input("Paste the full redirect URL (or just the code): ").strip()

    if redirected.startswith("http"):
        code = parse_qs(urlparse(redirected).query).get("code", [""])[0]
    else:
        code = redirected

    if not code:
        sys.exit("Could not extract authorization code.")

    tokens = _exchange_code(code)
    _save_tokens(tokens)
    print("Authorization successful. Tokens saved.")


def _exchange_code(code: str) -> dict:
    resp = requests.post(TOKEN_URL, data={
        "grant_type": "authorization_code",
        "client_id": CLIENT_ID,
        "client_secret": CLIENT_SECRET,
        "redirect_uri": REDIRECT_URI,
        "code": code,
    })
    resp.raise_for_status()
    data = resp.json()
    data["expires_at"] = time.time() + data.get("expires_in", 3600)
    return data


def _refresh_tokens(tokens: dict) -> dict:
    resp = requests.post(TOKEN_URL, data={
        "grant_type": "refresh_token",
        "client_id": CLIENT_ID,
        "client_secret": CLIENT_SECRET,
        "redirect_uri": REDIRECT_URI,
        "refresh_token": tokens["refresh_token"],
    })
    resp.raise_for_status()
    data = resp.json()
    data["expires_at"] = time.time() + data.get("expires_in", 3600)
    return data


def _get_access_token() -> str:
    tokens = _load_tokens()
    if not tokens:
        sys.exit("No tokens found. Run with --auth first.")
    if _token_expired(tokens):
        tokens = _refresh_tokens(tokens)
        _save_tokens(tokens)
    return tokens["access_token"]


# ---------------------------------------------------------------------------
# API client
# ---------------------------------------------------------------------------

class MoneyForwardClient:
    def __init__(self):
        self._token = _get_access_token()

    def _headers(self) -> dict:
        return {
            "Authorization": f"Bearer {self._token}",
            "Accept": "application/json",
        }

    def _get(self, path: str, params: dict | None = None) -> dict:
        url = f"{API_BASE}{path}"
        resp = requests.get(url, headers=self._headers(), params=params)
        resp.raise_for_status()
        return resp.json()

    # ------------------------------------------------------------------
    # Endpoint wrappers
    # ------------------------------------------------------------------

    def get_user(self) -> dict:
        """GET /api/v1/me"""
        return self._get("/me")

    def get_accounts(self) -> list:
        """GET /api/v1/accounts — all registered financial accounts."""
        return self._get("/accounts").get("accounts", [])

    def get_asset_summaries(self) -> list:
        """GET /api/v1/user_asset_summaries — asset totals by type."""
        return self._get("/user_asset_summaries").get("user_asset_summaries", [])

    def get_assets(self, page: int = 1) -> list:
        """GET /api/v1/user_assets — individual asset positions."""
        return self._get("/user_assets", {"page": page}).get("user_assets", [])

    def get_transactions(
        self,
        page: int = 1,
        per_page: int = 25,
        from_date: str | None = None,
        to_date: str | None = None,
    ) -> list:
        """
        GET /api/v1/transactions

        from_date / to_date format: YYYY-MM-DD
        """
        params: dict = {"page": page, "limit": per_page}
        if from_date:
            params["from"] = from_date
        if to_date:
            params["to"] = to_date
        return self._get("/transactions", params).get("transactions", [])

    def get_all_transactions(
        self,
        from_date: str | None = None,
        to_date: str | None = None,
    ) -> list:
        """Fetch every page of transactions and return a flat list."""
        results = []
        page = 1
        while True:
            batch = self.get_transactions(
                page=page, per_page=50,
                from_date=from_date, to_date=to_date,
            )
            if not batch:
                break
            results.extend(batch)
            page += 1
        return results


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------

def _pretty(obj) -> str:
    return json.dumps(obj, ensure_ascii=False, indent=2)


def main() -> None:
    args = sys.argv[1:]

    if "--auth" in args:
        authorize()
        return

    client = MoneyForwardClient()

    if not args or args[0] == "user":
        print(_pretty(client.get_user()))

    elif args[0] == "accounts":
        print(_pretty(client.get_accounts()))

    elif args[0] == "assets":
        print(_pretty(client.get_assets()))

    elif args[0] == "asset-summaries":
        print(_pretty(client.get_asset_summaries()))

    elif args[0] == "transactions":
        kwargs: dict = {}
        for arg in args[1:]:
            if arg.startswith("--from="):
                kwargs["from_date"] = arg.split("=", 1)[1]
            elif arg.startswith("--to="):
                kwargs["to_date"] = arg.split("=", 1)[1]
            elif arg == "--all":
                kwargs["all_pages"] = True
        if kwargs.pop("all_pages", False):
            print(_pretty(client.get_all_transactions(**kwargs)))
        else:
            print(_pretty(client.get_transactions(**kwargs)))

    else:
        print(
            "Usage:\n"
            "  python mf_api.py --auth                            # OAuth2 login\n"
            "  python mf_api.py user                              # current user\n"
            "  python mf_api.py accounts                          # linked accounts\n"
            "  python mf_api.py assets                            # asset positions\n"
            "  python mf_api.py asset-summaries                   # totals by type\n"
            "  python mf_api.py transactions [--from=YYYY-MM-DD] [--to=YYYY-MM-DD] [--all]\n"
        )


if __name__ == "__main__":
    main()
