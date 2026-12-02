"""Upload the controlled test clip and its existing evidence; no model call."""
import json
import os
import sys
from pathlib import Path
import httpx
root=Path(__file__).resolve().parents[1]
if str(root) not in sys.path:sys.path.insert(0,str(root))
url=os.environ.get('APP_URL','http://127.0.0.1:8000')
token=os.environ.get('APP_TOKEN','')
if not token:raise SystemExit('Load .env first: set -a; source .env; set +a')
with httpx.Client(base_url=url,headers={'Authorization':'Bearer '+token},trust_env=False,timeout=60) as client:
    with (root/'fixtures/late_text_test.mp4').open('rb') as handle:
        response=client.post('/api/videos',files={'file':('controlled_late_caption.mp4',handle,'video/mp4')})
    response.raise_for_status();video=response.json()
    response=client.post(f"/api/videos/{video['id']}/review",json={'report':json.loads((root/'fixtures/review.json').read_text())})
    response.raise_for_status()
print('Controlled demo uploaded with existing source-bound evidence.')
print('This does not run live speech transcription. Select the video in the app.')
print('Video ID:',video['id'])
