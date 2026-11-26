import os
import sys
import urllib.parse
import webbrowser
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from dotenv import load_dotenv
import requests

PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_ROOT))
load_dotenv(PROJECT_ROOT / "data" / ".env", override=False)
load_dotenv(PROJECT_ROOT / ".env", override=False)


def main():
    print("=" * 65)
    print("▶️ YOUTUBE SHORTS OAUTH2 REFRESH TOKEN GENERATOR")
    print("=" * 65)
    print("Создайте OAuth2 Client ID (Desktop app / Web app с http://localhost:8765/)")
    print("в Google Cloud Console (YouTube Data API v3 включён).\n")

    client_id = input(f"YT_CLIENT_ID [{os.getenv('YT_CLIENT_ID', '').strip()}]: ").strip() or os.getenv("YT_CLIENT_ID", "").strip()
    client_secret = input(f"YT_CLIENT_SECRET [{os.getenv('YT_CLIENT_SECRET', '').strip()}]: ").strip() or os.getenv("YT_CLIENT_SECRET", "").strip()
    if not (client_id and client_secret):
        print("❌ YT_CLIENT_ID и YT_CLIENT_SECRET обязательны!")
        sys.exit(1)

    redirect_uri = "http://localhost:8765/"
    auth_url = "https://accounts.google.com/o/oauth2/v2/auth?" + urllib.parse.urlencode({
        "client_id": client_id,
        "redirect_uri": redirect_uri,
        "response_type": "code",
        "scope": "https://www.googleapis.com/auth/youtube.upload https://www.googleapis.com/auth/youtube.readonly",
        "access_type": "offline",
        "prompt": "consent",
    })

    auth_code = None

    class CallbackHandler(BaseHTTPRequestHandler):
        def do_GET(self):
            nonlocal auth_code
            parsed = urllib.parse.urlparse(self.path)
            qs = urllib.parse.parse_qs(parsed.query)
            auth_code = (qs.get("code") or [None])[0]
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.end_headers()
            self.wfile.write("<h2>✅ Код получен! Можете закрыть вкладку и вернуться в консоль.</h2>".encode("utf-8"))

        def log_message(self, format, *args):
            pass

    print("\n🌐 Открываю браузер для авторизации в YouTube-канале...")
    print(f"Если браузер не открылся, перейдите вручную:\n{auth_url}\n")
    try:
        webbrowser.open(auth_url)
        server = HTTPServer(("127.0.0.1", 8765), CallbackHandler)
        server.timeout = 180
        for _ in range(5):
            server.handle_request()
            if auth_code:
                break
        server.server_close()
    except Exception:
        pass

    if not auth_code:
        auth_code = input("Вставьте параметр ?code=... из адресной строки браузера: ").strip()
    if not auth_code:
        print("❌ Код авторизации не получен.")
        sys.exit(1)

    resp = requests.post(
        "https://oauth2.googleapis.com/token",
        data={
            "code": auth_code,
            "client_id": client_id,
            "client_secret": client_secret,
            "redirect_uri": redirect_uri,
            "grant_type": "authorization_code",
        },
        timeout=20,
    )
    data = resp.json()
    refresh_token = data.get("refresh_token")
    if not refresh_token:
        print(f"❌ Не удалось получить refresh_token: {data}")
        sys.exit(1)

    print("\n" + "=" * 65)
    print("🎉 YT_REFRESH_TOKEN успешно получен:")
    print(refresh_token)
    print("\nВставьте YT_CLIENT_ID, YT_CLIENT_SECRET и YT_REFRESH_TOKEN")
    print("(или YT_YT1_REFRESH_TOKEN для конкретного канала) в Studio UI -> Настройки!")
    print("=" * 65)


if __name__ == "__main__":
    main()
