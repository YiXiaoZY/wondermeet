"""Read-only probe of a Hikvision NVR (e.g. DS-7832N-R2) over its ISAPI HTTP interface.

Two modes, neither changes anything on the device:

  1. Find the NVR (no password needed): scans the subnet for devices that answer
     like Hikvision (ISAPI 401 challenge / SDK port 8000).
       .venv-win\\Scripts\\python.exe scripts\\probe_hik_nvr.py --scan
       .venv-win\\Scripts\\python.exe scripts\\probe_hik_nvr.py --scan --subnet 192.168.1

  2. Read the NVR (needs its admin password): device info, channel list and
     online state, stream codecs, hard disks, recordings of the last 24 h,
     snapshot and event-stream availability.
       .venv-win\\Scripts\\python.exe scripts\\probe_hik_nvr.py --ip 192.168.1.118

The password is read from the NVR_PASS environment variable or asked for in the
terminal (not echoed, never written anywhere). The script stops at the first
401 so a wrong password costs one attempt, not dozens (Hikvision locks the
account after a handful of failures).
"""

import argparse
import concurrent.futures
import datetime as dt
import getpass
import os
import socket
import sys
import uuid
import xml.etree.ElementTree as ET

import httpx


class AuthFailed(Exception):
    pass


# ---------------------------------------------------------------- helpers

def strip_ns(root: ET.Element) -> ET.Element:
    for el in root.iter():
        if isinstance(el.tag, str) and '}' in el.tag:
            el.tag = el.tag.split('}', 1)[1]
    return root


def parse_xml(text: str) -> ET.Element:
    return strip_ns(ET.fromstring(text.encode('utf-8') if isinstance(text, str) else text))


def txt(el: ET.Element | None, path: str, default: str = '?') -> str:
    if el is None:
        return default
    found = el.find(path)
    return found.text.strip() if found is not None and found.text else default


def explain_401(response: httpx.Response) -> str:
    """Report what the NVR said (lock state, retries left) without echoing credentials."""
    detail = ''
    try:
        root = parse_xml(response.text)
        parts = []
        for tag, label in (('lockStatus', '锁定状态'), ('unlockTime', '解锁剩余秒'),
                           ('retryLoginTime', '剩余尝试次数'), ('subStatusCode', '原因')):
            value = txt(root, f'.//{tag}', '')
            if value:
                parts.append(f'{label}={value}')
        detail = '，'.join(parts)
    except ET.ParseError:
        detail = ' '.join(response.text.split())[:120]
    challenge = response.headers.get('www-authenticate', '（无）')[:80]
    return f'HTTP 401｜录像机返回：{detail or "（无内容）"}｜认证方式：{challenge}'


def get(client: httpx.Client, base: str, path: str, **kw) -> httpx.Response:
    response = client.request(kw.pop('method', 'GET'), base + path, **kw)
    if response.status_code == 401:
        raise AuthFailed(explain_401(response))
    return response


def section(title: str) -> None:
    print(f'\n== {title} ' + '=' * max(0, 50 - len(title) * 2))


# ---------------------------------------------------------------- scan mode

def port_open(ip: str, port: int, timeout: float = 0.6) -> bool:
    try:
        with socket.create_connection((ip, port), timeout=timeout):
            return True
    except OSError:
        return False


def sniff(ip: str) -> dict | None:
    http = port_open(ip, 80)
    sdk = port_open(ip, 8000)
    if not http and not sdk:
        return None
    info = {'ip': ip, 'sdk8000': sdk, 'rtsp554': port_open(ip, 554), 'realm': '', 'server': '', 'isapi': False}
    if http:
        try:
            with httpx.Client(timeout=2.0, trust_env=False) as c:
                r = c.get(f'http://{ip}/ISAPI/System/deviceInfo')
                info['isapi'] = r.status_code in (200, 401) and 'html' not in r.headers.get('content-type', '')
                info['realm'] = r.headers.get('www-authenticate', '')[:70]
                info['server'] = r.headers.get('server', '')[:30]
                act = c.get(f'http://{ip}/SDK/activateStatus')
                if act.status_code == 200 and 'Activated' in act.text:
                    info['isapi'] = True
        except httpx.HTTPError:
            pass
    return info if (info['isapi'] or info['sdk8000']) else None


def scan(subnet: str) -> int:
    ips = [f'{subnet}.{i}' for i in range(1, 255)]
    print(f'扫描 {subnet}.1-254，寻找海康设备（不需要密码，不登录）…')
    with concurrent.futures.ThreadPoolExecutor(max_workers=64) as pool:
        hits = [h for h in pool.map(sniff, ips) if h]
    if not hits:
        print('没找到海康设备。确认录像机和这台电脑在同一网段，或用 --subnet 指定。')
        return 1
    print(f'\n{"IP":<15} {"ISAPI":<6} {"8000":<5} {"554":<5} 认证提示 / Server')
    for h in sorted(hits, key=lambda h: int(h['ip'].rsplit('.', 1)[1])):
        print(f'{h["ip"]:<15} {"是" if h["isapi"] else "-":<6} {"开" if h["sdk8000"] else "-":<5} '
              f'{"开" if h["rtsp554"] else "-":<5} {h["realm"] or "-"} {h["server"]}')
    print('\n说明：8000 是海康 SDK 端口，同时开着 ISAPI 的基本就是海康设备。'
          '\n下一步：.venv-win\\Scripts\\python.exe scripts\\probe_hik_nvr.py --ip <上面的IP>')
    return 0


# ---------------------------------------------------------------- read mode

def probe_device(client, base):
    section('设备信息')
    r = get(client, base, '/ISAPI/System/deviceInfo')
    r.raise_for_status()
    root = parse_xml(r.text)
    for tag, label in (('deviceName', '名称'), ('model', '型号'), ('serialNumber', '序列号'),
                       ('firmwareVersion', '固件'), ('firmwareReleasedDate', '固件日期'),
                       ('deviceType', '类型')):
        print(f'  {label:<6} {txt(root, tag)}')


def probe_channels(client, base) -> list[str]:
    section('通道（接入的摄像头）')
    r = get(client, base, '/ISAPI/ContentMgmt/InputProxy/channels')
    if r.status_code != 200:
        print(f'  读不到通道列表（HTTP {r.status_code}）')
        return []
    channels = parse_xml(r.text).findall('.//InputProxyChannel')
    online = {}
    s = get(client, base, '/ISAPI/ContentMgmt/InputProxy/channels/status')
    if s.status_code == 200:
        for st in parse_xml(s.text).findall('.//InputProxyChannelStatus'):
            online[txt(st, 'id')] = txt(st, 'online')
    ids = []
    print(f'  {"通道":<5} {"在线":<6} {"摄像头IP":<16} {"协议":<10} 名称')
    for ch in channels:
        cid = txt(ch, 'id')
        ids.append(cid)
        src = ch.find('sourceInputPortDescriptor')
        state = {'true': '在线', 'false': '离线'}.get(online.get(cid, ''), '?')
        print(f'  D{cid:<4} {state:<6} {txt(src, "ipAddress"):<16} {txt(src, "proxyProtocol"):<10} {txt(ch, "name")}')
    print(f'  共 {len(ids)} 路，在线 {sum(v == "true" for v in online.values())} 路')
    return ids


def probe_streams(client, base, ids):
    section('码流编码（决定浏览器能不能播）')
    r = get(client, base, '/ISAPI/Streaming/channels')
    if r.status_code != 200:
        print(f'  读不到码流配置（HTTP {r.status_code}），数字通道的编码以摄像头自身为准')
        return
    rows = parse_xml(r.text).findall('.//StreamingChannel')
    if not rows:
        print('  录像机没有返回码流列表')
        return
    counts = {}
    for sc in rows:
        sid = txt(sc, 'id')
        codec = txt(sc, './/videoCodecType')
        res = f'{txt(sc, ".//videoResolutionWidth")}x{txt(sc, ".//videoResolutionHeight")}'
        kind = '主' if sid.endswith('01') else '子' if sid.endswith('02') else sid[-2:]
        counts[codec] = counts.get(codec, 0) + 1
        print(f'  {sid:<6} {kind}码流 {codec:<8} {res}')
    print('  汇总：' + '，'.join(f'{k} {v} 路' for k, v in counts.items()))
    if any('265' in k for k in counts):
        print('  ⚠ 有 H.265：Chrome 的 WebRTC 播不了，实时和回放都需要摄像头改 H.264')


def probe_storage(client, base):
    section('硬盘')
    r = get(client, base, '/ISAPI/ContentMgmt/Storage')
    if r.status_code != 200:
        print(f'  读不到硬盘信息（HTTP {r.status_code}）')
        return
    disks = parse_xml(r.text).findall('.//hdd')
    if not disks:
        print('  没有检测到硬盘（录像机可能没装盘，就没有录像可回放）')
    for d in disks:
        cap = int(txt(d, 'capacity', '0') or 0)
        free = int(txt(d, 'freeSpace', '0') or 0)
        used = f'{(cap - free) / cap:.0%}' if cap else '?'
        print(f'  盘{txt(d, "id")} {txt(d, "hddName", "")} 状态={txt(d, "status")} '
              f'容量={cap / 1024:.0f}GB 剩余={free / 1024:.0f}GB 已用={used} 属性={txt(d, "property", "-")}')


def probe_records(client, base, ids):
    section('最近 24 小时录像（每路取第 1 个主码流轨道）')
    # Use the NVR's own clock: this PC's time zone may differ from the device's.
    end = dt.datetime.now()
    t = get(client, base, '/ISAPI/System/time')
    if t.status_code == 200:
        local = txt(parse_xml(t.text), 'localTime', '')
        try:
            end = dt.datetime.fromisoformat(local.replace('Z', '+00:00')).replace(tzinfo=None)
        except ValueError:
            pass
    start = end - dt.timedelta(hours=24)
    fmt = '%Y-%m-%dT%H:%M:%SZ'  # Hikvision treats this as device local time
    print(f'  搜索范围（录像机时间）：{start:%m-%d %H:%M} → {end:%m-%d %H:%M}')
    found_any = False
    shown_error = False
    for cid in ids[:32]:
        track = f'{cid}01'
        body = f'''<?xml version="1.0" encoding="UTF-8"?>
<CMSearchDescription version="1.0" xmlns="http://www.isapi.org/ver20/XMLSchema">
  <searchID>{str(uuid.uuid4()).upper()}</searchID>
  <trackList><trackID>{track}</trackID></trackList>
  <timeSpanList><timeSpan><startTime>{start.strftime(fmt)}</startTime><endTime>{end.strftime(fmt)}</endTime></timeSpan></timeSpanList>
  <maxResults>40</maxResults>
  <searchResultPostion>0</searchResultPostion>
  <metadataList><metadataDescriptor>//recordType.meta.std-cgi.com</metadataDescriptor></metadataList>
</CMSearchDescription>'''
        r = get(client, base, '/ISAPI/ContentMgmt/search', method='POST', content=body,
                headers={'Content-Type': 'application/xml'})
        if r.status_code != 200:
            reason = ''
            if not shown_error:
                shown_error = True
                try:
                    root = parse_xml(r.text)
                    reason = f"（{txt(root, './/statusString', '')} / {txt(root, './/subStatusCode', '')}）"
                except ET.ParseError:
                    reason = '（' + ' '.join(r.text.split())[:120] + '）'
            print(f'  D{cid}: 搜索失败 HTTP {r.status_code}{reason}')
            continue
        root = parse_xml(r.text)
        items = root.findall('.//searchMatchItem')
        more = txt(root, 'responseStatusStrg', '')
        if items:
            found_any = True
            first = txt(items[0], './/startTime')
            last = txt(items[-1], './/endTime')
            print(f'  D{cid}: {len(items)}{"+" if more == "MORE" else ""} 段  {first} → {last}')
        else:
            print(f'  D{cid}: 无录像')
    if found_any:
        print('  回放地址格式：rtsp://录像机:554/Streaming/tracks/101?starttime=20261214T080000Z&endtime=20261214T081000Z')


def nvr_now(client, base) -> dt.datetime:
    t = get(client, base, '/ISAPI/System/time')
    if t.status_code == 200:
        try:
            local = txt(parse_xml(t.text), 'localTime', '')
            return dt.datetime.fromisoformat(local.replace('Z', '+00:00')).replace(tzinfo=None)
        except (ValueError, ET.ParseError):
            pass
    return dt.datetime.now()


def probe_retention(client, base, ids, days: int):
    section(f'录像时间轴（往前搜 {days} 天，找每路最早录像）')
    end = nvr_now(client, base)
    start = end - dt.timedelta(days=days)
    fmt = '%Y-%m-%dT%H:%M:%SZ'
    spans = []
    for cid in ids[:32]:
        body = f'''<?xml version="1.0" encoding="UTF-8"?>
<CMSearchDescription version="1.0" xmlns="http://www.isapi.org/ver20/XMLSchema">
  <searchID>{str(uuid.uuid4()).upper()}</searchID>
  <trackList><trackID>{cid}01</trackID></trackList>
  <timeSpanList><timeSpan><startTime>{start.strftime(fmt)}</startTime><endTime>{end.strftime(fmt)}</endTime></timeSpan></timeSpanList>
  <maxResults>1</maxResults>
  <searchResultPostion>0</searchResultPostion>
  <metadataList><metadataDescriptor>//recordType.meta.std-cgi.com</metadataDescriptor></metadataList>
</CMSearchDescription>'''
        r = get(client, base, '/ISAPI/ContentMgmt/search', method='POST', content=body,
                headers={'Content-Type': 'application/xml'})
        if r.status_code != 200:
            print(f'  D{cid}: 搜索失败 HTTP {r.status_code}')
            continue
        item = parse_xml(r.text).find('.//searchMatchItem')
        if item is None:
            print(f'  D{cid}: 无录像')
            continue
        raw = txt(item, './/startTime')
        try:
            first = dt.datetime.fromisoformat(raw.replace('Z', ''))
        except ValueError:
            print(f'  D{cid}: 最早 {raw}')
            continue
        length = end - first
        spans.append(length)
        print(f'  D{cid}: 最早 {first:%Y-%m-%d %H:%M}  → 可回看 {length.days} 天 {length.seconds // 3600} 小时')
    if spans:
        print(f'  汇总：最短 {min(spans).days} 天，最长 {max(spans).days} 天（录像机当前时间 {end:%Y-%m-%d %H:%M}）')
        if max(spans).days >= days - 1:
            print(f'  提示：最早录像已到搜索上限，实际可能更长，可加大 --retention')


def probe_extras(client, base, ids):
    section('其他接口可用性')
    if ids:
        r = get(client, base, f'/ISAPI/Streaming/channels/{ids[0]}01/picture')
        ok = r.status_code == 200 and r.headers.get('content-type', '').startswith('image')
        print(f'  抓图 D{ids[0]}：{"可用，" + str(len(r.content) // 1024) + "KB" if ok else "不可用 HTTP " + str(r.status_code)}')
    for path, label in (('/ISAPI/Event/triggers', '报警联动配置'),
                        ('/ISAPI/Event/notification/httpHosts', '报警推送（HTTP 主机）'),
                        ('/ISAPI/System/time', '设备时间')):
        r = get(client, base, path)
        extra = ''
        if path.endswith('time') and r.status_code == 200:
            extra = '，' + txt(parse_xml(r.text), 'localTime') + f'（本机 {dt.datetime.now():%Y-%m-%dT%H:%M:%S}）'
        print(f'  {label}：{"可用" if r.status_code == 200 else "HTTP " + str(r.status_code)}{extra}')
    print('  实时报警流 /ISAPI/Event/notification/alertStream 是长连接，探测时不打开')


def read_nvr(ip: str, user: str, port: int, records_only: bool = False, retention: int = 0) -> int:
    password = os.environ.get('NVR_PASS') or getpass.getpass(f'录像机账号 {user} 的密码（输入时不显示）：')
    base = f'http://{ip}' + (f':{port}' if port != 80 else '')
    print(f'只读探测 {base}（不做任何修改）')
    with httpx.Client(auth=httpx.DigestAuth(user, password), timeout=10.0, trust_env=False) as client:
        try:
            probe_device(client, base)
            ids = probe_channels(client, base)
            if retention:
                probe_retention(client, base, ids, retention)
                print('\n探测完成。')
                return 0
            if not records_only:
                probe_streams(client, base, ids)
                probe_storage(client, base)
            probe_records(client, base, ids)
            if not records_only:
                probe_extras(client, base, ids)
        except AuthFailed as exc:
            print(f'\n登录失败，已停止（避免多次失败导致锁定）：{exc}')
            print('检查：录像机的密码和摄像头不一定相同；在录像机网页 http://' + ip + ' 能否用同一账号登录。')
            return 2
        except httpx.HTTPError as exc:
            print(f'\n连接失败：{type(exc).__name__}: {exc}')
            return 1
        except ET.ParseError as exc:
            print(f'\n返回内容不是 XML（可能不是海康设备或 ISAPI 被关闭）：{exc}')
            return 1
    print('\n探测完成。把以上输出贴回来即可（不含密码）。')
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description='海康录像机只读探测（ISAPI）')
    parser.add_argument('--scan', action='store_true', help='扫描网段寻找海康设备，不需要密码')
    parser.add_argument('--subnet', default='192.168.1', help='扫描的网段前三段，默认 192.168.1')
    parser.add_argument('--ip', help='录像机 IP，读取详细信息（需要密码）')
    parser.add_argument('--port', type=int, default=80, help='录像机 HTTP 端口，默认 80')
    parser.add_argument('--records-only', action='store_true', help='只查设备、通道和录像，跳过其余部分')
    parser.add_argument('--retention', type=int, nargs='?', const=60, default=0, metavar='天数',
                        help='查每路最早录像，算出时间轴长度（默认往前搜 60 天）')
    parser.add_argument('--user', default=os.environ.get('NVR_USER', 'admin'))
    args = parser.parse_args()
    if args.ip:
        return read_nvr(args.ip, args.user, args.port, args.records_only, args.retention)
    return scan(args.subnet)


if __name__ == '__main__':
    sys.exit(main())
