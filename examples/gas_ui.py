"""
用 playwright-cli 操作 Apps Script 網頁編輯器，把本機檔案傳上去、部署網頁應用程式新版本（做法和眉角見 NOTES.md 第 9 節）。
Mac、Windows 都能跑。放在專案的 dev/，從專案根目錄執行；根目錄要有 .clasp.json（跟 clasp 同格式，這支只用兩個欄位）：
    {"scriptId": "<編輯器網址 /projects/ 後面那串>", "rootDir": "apps-script"}


    python dev/gas_ui.py open [--headed]     # 在 session gsheet 開這個專案的編輯器；第一次加 --headed，在跳出的視窗登入 Google
    python dev/gas_ui.py upload [檔名 ...]    # 上傳 rootDir 裡的 .gs/.html（線上沒有的自動新增），重新整理後逐字比對
    python dev/gas_ui.py verify               # 逐檔比對線上跟本機，不寫入
    python dev/gas_ui.py backup <資料夾>       # 把線上每個 .gs/.html 存下來（改版前留備份），順便跟本機比對
    python dev/gas_ui.py deploy "說明"         # 先逐檔比對，一致才部署：管理部署作業 → 編輯 → 建立新版本（網址不變）
    python dev/gas_ui.py close

前提：
- Google 帳號介面是繁體中文（按鈕靠「新增檔案」「部署」「管理部署作業」「建立新版本」這些字找）
- 專案已經有一個「網頁應用程式」部署作業（第一次部署要在編輯器手動做，見文件）
- appsscript.json 不經過這支工具：編輯器預設不顯示它，要改就到專案設定勾「在編輯器中顯示 appsscript.json」後手動貼

眉角（2026-10-23～11-06 踩過）：
- 新增檔案後要確認編輯器真的切到新檔才寫入，不然會蓋掉前一個檔案（這裡會檢查，沒切到就跳過）
- 已存在的檔案會比對開頭 12 個字確認開對檔，所以「改到檔案開頭」時會被跳過，要手動貼或先改別處
- 左側導覽列被游標撐開時會擋住檔案列表，每次點檔案前先把滑鼠移開
- 有畫面的編輯器視窗，使用者打字會跑進去（打進過「ˋ」「門」，帶著部署後 Web App 整個壞掉），
  所以部署前一定逐檔比對、操作完讓編輯器失去焦點；平常用無畫面開
- 部署完新版本要 1、2 分鐘才生效
"""
import json
import os
import shutil
import subprocess
import sys
import tempfile

SESSION = 'gsheet'
EXTS = ('.gs', '.html')


def project():
    path = os.path.join(os.getcwd(), '.clasp.json')
    if not os.path.exists(path):
        sys.exit('這個資料夾沒有 .clasp.json：請在專案根目錄執行（複製 .clasp.json.example 改名並填 scriptId）')
    conf = json.load(open(path, encoding='utf-8'))
    if not conf.get('scriptId') or 'scriptId' in conf['scriptId']:
        sys.exit('.clasp.json 的 scriptId 還沒填')
    return conf['scriptId'], os.path.join(os.getcwd(), conf.get('rootDir') or '.')


def editor_url(script_id):
    return f'https://script.google.com/home/projects/{script_id}/edit'


OPEN_FILE = """
  const fileOption = (file) => page.getByRole('option', { name: new RegExp('(^|「)' + file.replace('.', '\\\\.') + '(」|$)') });
  const open = async (file) => {
    await page.mouse.move(900, 450);
    await page.waitForTimeout(600);
    await fileOption(file).click();
    await page.waitForTimeout(1500);
  };
  const editorValue = () => page.evaluate(() => monaco.editor.getEditors()[0].getModel().getValue());
  await page.waitForFunction(() => window.monaco && monaco.editor.getEditors().length > 0, null, { timeout: 45000 });
  await page.getByRole('option').first().waitFor({ timeout: 30000 });
"""

UPLOAD = """async page => {
  const files = %s;
""" + OPEN_FILE + """
  const out = {};
  for (const [file, code] of Object.entries(files)) {
    const dot = file.lastIndexOf('.');
    const base = file.slice(0, dot), ext = file.slice(dot + 1);
    if (!(await fileOption(file).count())) {
      await page.mouse.move(900, 450);
      await page.waitForTimeout(500);
      await page.getByLabel('新增檔案').click();
      await page.waitForTimeout(1200);
      await page.getByRole('menuitem', { name: ext === 'html' ? 'HTML' : '指令碼' }).click();
      await page.waitForTimeout(1500);
      await page.keyboard.insertText(base);
      await page.keyboard.press('Enter');
      await page.waitForTimeout(3000);
      await open(file);
      const cur = (await editorValue()).trim();
      const fresh = ext === 'html' ? /^<!DOCTYPE html>/i.test(cur) && cur.length < 200 : /^function myFunction\\(\\)/.test(cur);
      if (!fresh) { out[file] = '新增後編輯器沒切到新檔，跳過：' + cur.slice(0, 30); continue; }
      out[file] = '新增・';
    } else {
      await open(file);
      // 確認編輯器真的切到這個檔案：開頭要跟本機版本一樣（檔案開頭不常改）
      const head = await editorValue();
      if (head.slice(0, 12) !== code.slice(0, 12)) { out[file] = '開頭不符，跳過：' + head.slice(0, 20); continue; }
      out[file] = '';
    }
    await page.evaluate((c) => monaco.editor.getEditors()[0].getModel().setValue(c), code);
    await page.locator('.monaco-editor textarea').first().focus();
    await page.keyboard.press('ControlOrMeta+s');
    await page.waitForTimeout(4000);
    out[file] += 'written';
  }
  await page.reload();
  await page.waitForFunction(() => window.monaco && monaco.editor.getEditors().length > 0, null, { timeout: 30000 });
  await page.waitForTimeout(2500);
  for (const [file, code] of Object.entries(files)) {
    if (!out[file].endsWith('written')) continue;
    await open(file);
    const v = await editorValue();
    out[file] += v === code ? '｜重新整理後一致' : `｜不一致（線上 ${v.length}／本機 ${code.length}）`;
  }
  await page.mouse.move(900, 450);
  await page.evaluate(() => document.activeElement && document.activeElement.blur());
  return JSON.stringify(out);
}"""

VERIFY = """async page => {
  const files = %s;
""" + OPEN_FILE + """
  const out = {};
  for (const [file, code] of Object.entries(files)) {
    if (!(await fileOption(file).count())) { out[file] = '線上沒有這個檔'; continue; }
    await open(file);
    const v = await editorValue();
    if (v === code) continue;
    let i = 0;
    while (i < v.length && v[i] === code[i]) i++;
    out[file] = `線上 ${v.length}／本機 ${code.length} 字，第 ${i} 字起：線上「${v.slice(Math.max(0, i - 10), i + 20)}」`;
  }
  await page.mouse.move(900, 450);
  await page.evaluate(() => document.activeElement && document.activeElement.blur());
  return JSON.stringify(out);
}"""

PULL = """async page => {
""" + OPEN_FILE + """
  // 檔名後面跟著換行和「更多」圖示的私用區字元，所以用正規表示式取
  const names = (await page.getByRole('option').allInnerTexts()).map((t) => (t.match(/^\\s*(\\S+\\.(?:gs|html))(?:\\s|$)/) || [])[1]).filter(Boolean);
  const out = {};
  for (const n of names) {
    await open(n);
    out[n] = await editorValue();
  }
  await page.mouse.move(900, 450);
  await page.evaluate(() => document.activeElement && document.activeElement.blur());
  return JSON.stringify(out);
}"""

DEPLOY = """async page => {
  await page.mouse.move(900, 450);
  await page.getByRole('button', { name: '部署' }).click();
  await page.waitForTimeout(1200);
  await page.getByRole('menuitem', { name: /管理部署作業/ }).click();
  await page.waitForTimeout(3000);
  await page.getByRole('button', { name: '編輯' }).click();
  await page.waitForTimeout(1500);
  await page.getByRole('combobox', { name: /^版本/ }).click();
  await page.waitForTimeout(1200);
  await page.getByRole('option', { name: '建立新版本' }).click();
  await page.waitForTimeout(1000);
  await page.getByRole('textbox', { name: '說明' }).fill(%s);
  await page.getByRole('button', { name: '部署', exact: true }).last().click();
  const dlg = page.locator('[role=dialog]').filter({ hasText: '已成功更新部署作業' });
  await dlg.first().waitFor({ timeout: 90000 });
  const t = (await dlg.first().innerText()).replace(/https:\\/\\/script\\.google\\.com\\/macros\\/s\\/[A-Za-z0-9_-]+\\/exec/g, '<網址不變>');
  await page.getByRole('button', { name: '完成' }).click();
  return JSON.stringify(t.split('\\n').slice(0, 4).join(' / '));
}"""


def cli(*args):
    exe = shutil.which('playwright-cli') or 'playwright-cli'  # Windows 上是 playwright-cli.cmd，要靠 which 找
    return subprocess.run([exe, f'-s={SESSION}', *args], capture_output=True, text=True,
                          encoding='utf-8', errors='replace', cwd=tempfile.gettempdir())


def session_open():
    r = cli('list')
    lines = r.stdout.splitlines()
    for i, line in enumerate(lines):
        if line.strip() == f'- {SESSION}:':
            return any('status: open' in l for l in lines[i + 1:i + 3])
    return False


def select_editor_tab(script_id):
    for line in cli('tab-list').stdout.splitlines():
        if script_id in line and line.strip().startswith('- '):
            cli('tab-select', line.strip()[2:].split(':')[0])
            return
    sys.exit(f'session {SESSION} 裡沒有開這個專案的編輯器：先跑 python dev/gas_ui.py open')


def run_js(script_id, js):
    select_editor_tab(script_id)
    fd, path = tempfile.mkstemp(suffix='.js')
    with os.fdopen(fd, 'w', encoding='utf-8') as f:
        f.write(js)
    try:
        r = cli('--raw', 'run-code', f'--filename={path}')
    finally:
        os.remove(path)
    lines = [l for l in r.stdout.splitlines() if l.strip()]
    try:
        return json.loads(json.loads(lines[-1]))
    except Exception:
        sys.exit(f'執行失敗：{r.stdout[-800:]} {r.stderr[-800:]}')


def read_text(path):
    # Windows 上 git 可能把換行轉成 CRLF；編輯器裡一律是 LF，不轉的話逐字比對永遠不一致
    with open(path, encoding='utf-8', newline='') as f:
        return f.read().replace('\r\n', '\n')


def local_files(root, names=None):
    names = names or sorted(f for f in os.listdir(root) if f.endswith(EXTS))
    missing = [n for n in names if not os.path.exists(os.path.join(root, n))]
    if missing:
        sys.exit('本機沒有：' + '、'.join(missing) + '（檔名要含副檔名，例如 Main.gs）')
    return {n: read_text(os.path.join(root, n)) for n in names}


def main():
    if len(sys.argv) < 2:
        sys.exit(__doc__)
    cmd, args = sys.argv[1], sys.argv[2:]
    script_id, root = project()
    show = lambda x: print(json.dumps(x, ensure_ascii=False, indent=1))
    if cmd == 'open':
        url = editor_url(script_id)
        if session_open():
            cli('tab-new', url)
        else:
            cli('open', url, '--persistent', *(['--headed'] if '--headed' in args else []))
        print('已開啟。第一次要用 --headed 在視窗裡登入 Google；登入過之後無畫面開即可（使用者打字不會跑進編輯器）')
    elif cmd == 'close':
        cli('close')
        print('已關閉')
    elif cmd == 'upload':
        show(run_js(script_id, UPLOAD % json.dumps(local_files(root, args or None), ensure_ascii=False)))
    elif cmd == 'verify':
        diff = run_js(script_id, VERIFY % json.dumps(local_files(root), ensure_ascii=False))
        show(diff) if diff else print('線上跟本機逐字一致')
    elif cmd == 'backup':
        if not args:
            sys.exit('要給備份資料夾，例如 python dev/gas_ui.py backup ../_封存/apps-script_2027-01-01_改版前')
        online = run_js(script_id, PULL)
        os.makedirs(args[0], exist_ok=True)
        for name, code in online.items():
            with open(os.path.join(args[0], name), 'w', encoding='utf-8', newline='\n') as f:
                f.write(code)
        local = local_files(root)
        diff = sorted(n for n in set(online) | set(local) if online.get(n) != local.get(n))
        print(f'已存 {len(online)} 個檔到 {args[0]}；跟本機' + (f"不一致：{'、'.join(diff)}" if diff else '完全一致'))
    elif cmd == 'deploy':
        if not args:
            sys.exit('要給版本說明，例如 python dev/gas_ui.py deploy "修正報到提示"')
        diff = run_js(script_id, VERIFY % json.dumps(local_files(root), ensure_ascii=False))
        if diff:
            sys.exit('線上跟本機不一致，沒有部署：\n' + json.dumps(diff, ensure_ascii=False, indent=1))
        print(run_js(script_id, DEPLOY % json.dumps(args[0], ensure_ascii=False)))
    else:
        sys.exit(__doc__)


if __name__ == '__main__':
    main()
