"""上傳憑證要讀得到 config/.env；全用假憑證，不連線也不上傳"""

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

pytest.importorskip("googleapiclient")

ROOT = Path(__file__).parent.parent
VARS = ("BILIBILI_COOKIE", "BILIBILI_CSRF", "YOUTUBE_CLIENT_ID", "YOUTUBE_CLIENT_SECRET",
        "YOUTUBE_REDIRECT_URI", "YOUTUBE_TOKEN_PATH")

SCRIPT = """
import json
from src.pipeline import VideoDubPipeline
result = {}
try:
    b = VideoDubPipeline(upload_platforms=["bilibili"]).uploaders["bilibili"]
    result["bilibili"] = [b.cookie, b.csrf]
except ValueError as e:
    result["bilibili"] = str(e)
y = VideoDubPipeline(upload_platforms=["youtube"]).uploaders["youtube"]
result["youtube"] = [y.client_id, y.client_secret, y.redirect_uri, y.token_path.as_posix()]
print(json.dumps(result))
"""


def run_with(tmp_path, env_file: str, **env) -> dict:
    """在另一個目錄放 config/.env，用全新的行程建立上傳模組，跟實際執行一樣"""
    (tmp_path / "config").mkdir()
    (tmp_path / "config" / ".env").write_text(env_file, encoding="utf-8")
    clean = {k: v for k, v in os.environ.items() if k.upper() not in VARS}
    done = subprocess.run(
        [sys.executable, "-c", SCRIPT], cwd=tmp_path, capture_output=True, text=True, encoding="utf-8",
        env={**clean, "PYTHONPATH": str(ROOT), "PYTHONIOENCODING": "utf-8", **env},
    )
    assert done.returncode == 0, done.stderr
    return json.loads(done.stdout.splitlines()[-1])


FAKE = """\
BILIBILI_COOKIE=SESSDATA=fake%2C1; bili_jct=from-cookie; DedeUserID=1
YOUTUBE_CLIENT_ID=fake-id
YOUTUBE_CLIENT_SECRET=fake-secret
YOUTUBE_REDIRECT_URI=http://localhost:9999/cb
YOUTUBE_TOKEN_PATH=./elsewhere/token.json
"""


def test_credentials_come_from_env_file(tmp_path):
    result = run_with(tmp_path, FAKE)
    assert result["bilibili"] == ["SESSDATA=fake%2C1; bili_jct=from-cookie; DedeUserID=1", "from-cookie"]
    assert result["youtube"] == ["fake-id", "fake-secret", "http://localhost:9999/cb", "elsewhere/token.json"]


def test_environment_variable_overrides_env_file(tmp_path):
    result = run_with(tmp_path, FAKE, BILIBILI_COOKIE="bili_jct=from-env", YOUTUBE_CLIENT_ID="env-id")
    assert result["bilibili"] == ["bili_jct=from-env", "from-env"]
    assert result["youtube"][0] == "env-id"


def test_untouched_example_counts_as_missing(tmp_path):
    result = run_with(tmp_path, (ROOT / "config" / ".env.example").read_text(encoding="utf-8"))
    assert result["bilibili"] == "缺少 BILIBILI_COOKIE"
    assert result["youtube"][:2] == [None, None]


def test_example_csrf_does_not_override_real_cookie(tmp_path):
    # 只填了 Cookie、BILIBILI_CSRF 還是範例值時，要用 Cookie 裡的 bili_jct
    result = run_with(tmp_path, FAKE + "BILIBILI_CSRF=your_bili_jct_value\n")
    assert result["bilibili"][1] == "from-cookie"
