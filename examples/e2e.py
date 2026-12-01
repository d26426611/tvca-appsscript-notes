"""
對已部署的 Web App 做實機測試（做法見 NOTES.md 第 10 節）：開沒有登入 Google 的瀏覽器 session，用存好的網址和密碼登入。Mac、Windows 都能跑。
從專案根目錄執行：

    python test/e2e.py open t1 報到台A          # 開瀏覽器（session t1）並登入，電腦名稱「報到台A」
    python test/e2e.py run  t1 test/e2e_flow.js   # 在已登入的頁面跑一段 JS：async (page, frame, api) => {...}

- 網址、密碼的「名稱」寫在 local-config.json（只放名稱，值存在鑰匙圈／認證管理員，用 dev/secret.py set 存）
- 預設用修改密碼；E2E_PASSWORD=view_password 改用檢視密碼（也可以直接給密碼的名稱）
- 檔案.js 回傳可 JSON 化的值。密碼只經由暫存檔傳給 playwright-cli，用完即刪、不印出來
- JS 裡出現 __SEATS__ 會換成 dev/seats.json 的內容（大批資料要帶進頁面時用，例如匯入座位圖）
- 會寫入的測試（e2e_flow.js 等）只能對測試表跑：腳本開頭會檢查有沒有「測試來賓」，沒有就拒絕
- Windows：密碼走 keyring，要用 uv run --with keyring python test/e2e.py ...
"""
import json
import os
import shutil
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
DEV = os.path.join(HERE, '..', 'dev')
sys.path[:0] = [HERE, DEV]  # secret.py 放在同一層或 ../dev 都可以
from secret import get as secret  # noqa: E402


def config():
    # 格式：{"secrets": {"url": "我的app-webapp-url", "password": "我的app-password", "view_password": "我的app-view-password"}}
    for folder in (HERE, DEV):
        path = os.path.join(folder, 'local-config.json')
        if os.path.exists(path):
            return json.load(open(path, encoding='utf-8'))['secrets']
    sys.exit('缺 local-config.json（放在這支旁邊或 ../dev/，寫網址、密碼在鑰匙圈／認證管理員裡的「名稱」）')


def password_name():
    names = config()
    want = os.environ.get('E2E_PASSWORD')
    if not want:
        return names['password']
    return names.get(want, want)


def cli(session, *args):
    exe = shutil.which('playwright-cli') or 'playwright-cli'
    return subprocess.run([exe, f'-s={session}', *args], capture_output=True, text=True,
                          encoding='utf-8', errors='replace', cwd=tempfile.gettempdir())


PRELUDE = """
  const frameOf = () => page.frames().find((f) => f.name() === 'userHtmlFrame');
  const frame = frameOf();
  const api = (method, args) => frame.evaluate(({ method, password, args }) => new Promise((ok, no) => {
    google.script.run.withSuccessHandler(ok).withFailureHandler((e) => no(new Error(String(e)))).api(method, password, args || {});
  }), { method, password: PASSWORD, args });
"""

LOGIN = """async page => {
  await page.goto(%s);
  let frame = null;
  for (let i = 0; i < 40 && !frame; i++) {
    frame = page.frames().find((f) => f.name() === 'userHtmlFrame');
    if (!frame) await page.waitForTimeout(500);
  }
  if (!frame) return JSON.stringify({ error: '找不到 app 框架', url: page.url().slice(0, 60) });
  await frame.waitForSelector('#loginForm', { timeout: 20000 });
  const t0 = Date.now();
  const saved = await frame.evaluate(() => Object.keys(localStorage).some((k) => /\\.password$/.test(k) && localStorage.getItem(k)));
  if (!saved) {
    await frame.fill('#loginPassword', %s);
    await frame.fill('#loginDevice', %s);
    await frame.click('#loginSubmit');
  }
  await frame.waitForSelector('#app:not([hidden])', { timeout: 90000 });
  const txt = async (sel) => ((await frame.$(sel)) ? frame.textContent(sel) : null);
  return JSON.stringify({ loginMs: Date.now() - t0, arrived: await txt('#statArrived'), total: await txt('#statTotal'), issues: await txt('#issuesCount') });
}"""


def run_file(session, js):
    fd, path = tempfile.mkstemp(suffix='.js')
    try:
        with os.fdopen(fd, 'w', encoding='utf-8') as f:
            f.write(js)
        r = cli(session, '--raw', 'run-code', f'--filename={path}')
    finally:
        os.remove(path)
    return r, [l for l in r.stdout.splitlines() if l.strip()]


def main():
    if len(sys.argv) < 4 or sys.argv[1] not in ('open', 'run'):
        sys.exit(__doc__)
    cmd, session = sys.argv[1], sys.argv[2]
    if cmd == 'open':
        url = secret(config()['url'])
        cli(session, 'open', 'about:blank')
        cli(session, 'resize', '1440', '900')
        r, lines = run_file(session, LOGIN % (json.dumps(url), json.dumps(secret(password_name())), json.dumps(sys.argv[3])))
        print(lines[-1] if lines else r.stderr[-800:])
        return
    body = open(sys.argv[3], encoding='utf-8').read()
    if '__SEATS__' in body:
        seats = os.path.join(DEV, 'seats.json')
        body = body.replace('__SEATS__', json.dumps(json.load(open(seats, encoding='utf-8')), ensure_ascii=False))
    wrapped = 'async page => {\n  const PASSWORD = %s;\n%s\n  const fn = %s;\n  return JSON.stringify(await fn(page, frame, api));\n}' % (
        json.dumps(secret(password_name())), PRELUDE, body)
    r, lines = run_file(session, wrapped)
    try:
        print(json.dumps(json.loads(json.loads(lines[-1])), ensure_ascii=False, indent=1))
    except Exception:
        sys.exit(f'執行失敗：{r.stdout[-1500:]} {r.stderr[-500:]}')


if __name__ == '__main__':
    main()
