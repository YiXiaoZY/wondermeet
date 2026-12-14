"""Switch Dahua cameras' video encoding to H.264 so browsers can play them over WebRTC.

Most browsers (Chrome, Firefox, phones) only accept H.264 in WebRTC; go2rtc does
not transcode, so an H.265 camera shows nothing. This script uses the Dahua HTTP
API (configManager.cgi, digest auth) on each camera.

Default is read-only: it prints each camera's current encoding. Add --apply to
change it. The password is read from the CAM_PASS environment variable or asked
for in the terminal (not echoed, never written anywhere).

Usage (from the wondermeet folder):
  .venv-win\\Scripts\\python.exe scripts\\set_dahua_h264.py                 # show current encoding
  .venv-win\\Scripts\\python.exe scripts\\set_dahua_h264.py --apply         # main + sub stream -> H.264
  .venv-win\\Scripts\\python.exe scripts\\set_dahua_h264.py --apply --sub-only
  .venv-win\\Scripts\\python.exe scripts\\set_dahua_h264.py --ips 192.168.1.70 192.168.1.71
"""

import argparse
import getpass
import os
import sys

import httpx

STREAMS = {'main': 'MainFormat', 'sub': 'ExtraFormat'}
LABELS = {'main': '主码流', 'sub': '子码流'}


def explain_401(response: httpx.Response) -> str:
    """Report what the camera actually said, without echoing any credentials."""
    body = ' '.join(response.text.split())[:160] or '（无内容）'
    challenge = response.headers.get('www-authenticate', '（无）')[:80]
    hint = ''
    if 'lock' in body.lower():
        hint = ' → 账号被锁定，等半小时再试'
    return f'HTTP 401｜摄像头返回：{body}｜认证方式：{challenge}{hint}'


def read_encoding(client: httpx.Client, ip: str) -> dict:
    response = client.get(
        f'http://{ip}/cgi-bin/configManager.cgi', params={'action': 'getConfig', 'name': 'Encode'}
    )
    if response.status_code == 401:
        raise PermissionError(explain_401(response))
    response.raise_for_status()
    found = {}
    for line in response.text.splitlines():
        line = line.strip()
        for key, fmt in STREAMS.items():
            if line.startswith(f'table.Encode[0].{fmt}[0].Video.Compression='):
                found[key] = line.split('=', 1)[1]
    if not found:
        raise RuntimeError('读不到编码配置（可能不是大华设备或接口不同）')
    return found


def write_h264(client: httpx.Client, ip: str, keys: list[str]) -> None:
    params = {'action': 'setConfig'}
    for key in keys:
        params[f'Encode[0].{STREAMS[key]}[0].Video.Compression'] = 'H.264'
    response = client.get(f'http://{ip}/cgi-bin/configManager.cgi', params=params)
    if response.status_code == 401:
        raise PermissionError(explain_401(response))
    response.raise_for_status()
    if 'OK' not in response.text:
        raise RuntimeError(f'摄像头拒绝修改：{response.text.strip()[:120]}')


def describe(enc: dict) -> str:
    return '，'.join(f'{LABELS[k]} {enc.get(k, "?")}' for k in STREAMS)


def main() -> int:
    parser = argparse.ArgumentParser(description='把大华摄像头的视频编码改成 H.264')
    parser.add_argument('--ips', nargs='*', default=[f'192.168.1.{i}' for i in range(70, 86)])
    parser.add_argument('--user', default=os.environ.get('CAM_USER', 'admin'))
    parser.add_argument('--apply', action='store_true', help='真正修改；不加只读取当前编码')
    parser.add_argument('--sub-only', action='store_true', help='只改子码流（小画面），主码流保持不变')
    args = parser.parse_args()

    password = os.environ.get('CAM_PASS') or getpass.getpass(f'摄像头账号 {args.user} 的密码（输入时不显示）：')
    keys = ['sub'] if args.sub_only else ['main', 'sub']
    auth = httpx.DigestAuth(args.user, password)
    changed = unchanged = failed = 0

    print('模式：' + ('修改为 H.264（' + '、'.join(LABELS[k] for k in keys) + '）' if args.apply else '只读，不做修改'))
    with httpx.Client(auth=auth, timeout=8.0, trust_env=False) as client:
        for ip in args.ips:
            try:
                before = read_encoding(client, ip)
                todo = [k for k in keys if before.get(k) != 'H.264']
                if not args.apply:
                    note = '需要修改' if todo else '已是 H.264'
                    print(f'{ip:<15} {describe(before)}  → {note}')
                    continue
                if not todo:
                    print(f'{ip:<15} {describe(before)}  → 已是 H.264，跳过')
                    unchanged += 1
                    continue
                write_h264(client, ip, todo)
                after = read_encoding(client, ip)
                ok = all(after.get(k) == 'H.264' for k in keys)
                print(f'{ip:<15} {describe(before)}  →  {describe(after)}  {"成功" if ok else "未生效"}')
                changed += ok
                failed += not ok
            except PermissionError as exc:
                print(f'{ip:<15} 失败：{exc}')
                failed += 1
            except (httpx.HTTPError, RuntimeError) as exc:
                print(f'{ip:<15} 失败：{type(exc).__name__}: {exc}')
                failed += 1

    if args.apply:
        print(f'\n完成：修改 {changed} 台，原本就是 H.264 {unchanged} 台，失败 {failed} 台。')
        if changed:
            print('摄像头切换编码会断流几秒；之后刷新「场馆监控」页面即可。')
    return 1 if failed else 0


if __name__ == '__main__':
    sys.exit(main())
