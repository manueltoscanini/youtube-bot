import os
import sys
import pickle
from google_auth_oauthlib.flow import InstalledAppFlow
from googleapiclient.discovery import build

SCOPES = [
    'https://www.googleapis.com/auth/youtube',
    'https://www.googleapis.com/auth/youtube.upload'
]

BASE_DIR = os.environ.get("YOUTUBE_BOT_HOME", os.path.dirname(os.path.abspath(__file__)))
CLIENT_SECRET_FILE = os.path.join(BASE_DIR, "client_secret.com.json")

def auth_channel(channel_name):
    channel_dir = os.path.join(BASE_DIR, "channels", channel_name)
    if not os.path.exists(channel_dir):
        print(f"❌ Error: El canal '{channel_name}' no existe en {channel_dir}")
        return

    token_file = os.path.join(channel_dir, "token.pickle")

    print("=" * 60)
    print(f"🔐 AUTORIZANDO CANAL DE YOUTUBE: {channel_name.upper()}")
    print("=" * 60)
    print("👉 Se va a abrir una ventana en tu navegador.")
    print(f"👉 Inicia sesión con tu cuenta de Google y SELECCIONA el canal '{channel_name.capitalize()}'.")
    print("-" * 60)

    flow = InstalledAppFlow.from_client_secrets_file(CLIENT_SECRET_FILE, SCOPES)
    credentials = flow.run_local_server(port=0, access_type="offline", prompt="consent")

    with open(token_file, "wb") as f:
        pickle.dump(credentials, f)

    # Verificar qué canal se autorizó
    youtube = build('youtube', 'v3', credentials=credentials)
    resp = youtube.channels().list(part='snippet', mine=True).execute()
    channels = resp.get('items', [])
    if channels:
        ch_title = channels[0]['snippet']['title']
        ch_custom = channels[0]['snippet'].get('customUrl', 'Sin handle')
        print(f"\n🎉 ¡ÉXITO! Canal conectado: {ch_title} ({ch_custom})")
        print(f"💾 Credenciales guardadas en: {token_file}")
    else:
        print("\n✅ Credenciales guardadas exitosamente.")

if __name__ == "__main__":
    if len(sys.argv) < 2:
        print("Uso: python auth_channel.py <nombre_canal>")
        print("Ejemplos:")
        print("  python auth_channel.py cosmobite")
        print("  python auth_channel.py mythosbite")
        print("  python auth_channel.py cryptobite")
    else:
        auth_channel(sys.argv[1].lower())
