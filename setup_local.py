"""Create local secrets without overwriting an existing configuration."""
import secrets
from pathlib import Path
root=Path(__file__).resolve().parent
path=root/'.env'
if path.exists():
    raise SystemExit('.env already exists; existing settings were preserved.')
password=secrets.token_urlsafe(24)
token=secrets.token_urlsafe(32)
with path.open('x',encoding='utf-8') as handle:
    handle.write(f'APP_TOKEN={token}\nPOSTGRES_PASSWORD={password}\nDATABASE_URL=postgresql+psycopg://agentproof:{password}@127.0.0.1:5432/agentproof\nSTORAGE_DIR=./storage\nGEMINI_API_KEY=\nGEMINI_MODEL=\n')
path.chmod(0o600)
print('Created .env. Keep it private. Open it locally to copy APP_TOKEN into the app.')
