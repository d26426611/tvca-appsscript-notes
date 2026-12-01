"""
跨平台的密碼存取：macOS 用鑰匙圈（security 指令），Windows 用「認證管理員」（keyring 套件）。
只存「名稱 → 值」，值不會印出來，也不要寫進任何檔案或指令。

    python dev/secret.py set   <名稱>    # 隱藏輸入：貼上（Windows 終端機按右鍵或 Ctrl+V）後按 Enter
    python dev/secret.py check <名稱>    # 只回報有沒有、幾個字
    python dev/secret.py delete <名稱>

Windows 要 keyring 套件，用 uv 帶：
    uv run --with keyring python dev/secret.py set 我的app-password

其他腳本這樣讀：
    sys.path.insert(0, <dev 資料夾>); from secret import get; get('tvca-xxx-password')
"""
import getpass
import subprocess
import sys

ACCOUNT = 'tvca'  # Windows 認證管理員裡的使用者欄；macOS 照舊用登入的使用者名稱


def _keyring():
    try:
        import keyring
    except ImportError:
        sys.exit('缺 keyring 套件：改用 uv run --with keyring python ...')
    return keyring


def get(name):
    if sys.platform == 'darwin':
        r = subprocess.run(['security', 'find-generic-password', '-s', name, '-w'], capture_output=True, text=True)
        if r.returncode != 0:
            sys.exit(f'鑰匙圈裡沒有「{name}」，先跑 secret.py set {name}')
        return r.stdout.strip()
    value = _keyring().get_password(name, ACCOUNT)
    if value is None:
        sys.exit(f'認證管理員裡沒有「{name}」，先跑 secret.py set {name}')
    return value


def put(name, value):
    if sys.platform == 'darwin':
        subprocess.run(['security', 'add-generic-password', '-U', '-a', getpass.getuser(), '-s', name, '-w', value], check=True, capture_output=True)
    else:
        _keyring().set_password(name, ACCOUNT, value)


def delete(name):
    if sys.platform == 'darwin':
        subprocess.run(['security', 'delete-generic-password', '-s', name], capture_output=True)
    else:
        try:
            _keyring().delete_password(name, ACCOUNT)
        except Exception:
            pass


def main():
    if len(sys.argv) != 3 or sys.argv[1] not in ('set', 'check', 'delete'):
        sys.exit(__doc__)
    cmd, name = sys.argv[1], sys.argv[2]
    if cmd == 'set':
        value = getpass.getpass(f'貼上「{name}」的值（畫面不會顯示），按 Enter：').strip()
        if not value:
            sys.exit('沒有輸入，未儲存')
        put(name, value)
        print(f'已存「{name}」，{len(value)} 個字')
    elif cmd == 'check':
        print(f'「{name}」有存，{len(get(name))} 個字')
    else:
        delete(name)
        print(f'已刪除「{name}」（原本沒有也不會報錯）')


if __name__ == '__main__':
    main()
