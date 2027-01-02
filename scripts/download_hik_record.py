"""Download recorded video from a Hikvision NVR for one camera and time window.

Read-only: it searches the NVR's recordings (ISAPI ContentMgmt/search) and
downloads the matching segments (ISAPI ContentMgmt/download). Nothing on the
NVR is changed. Times are NVR local time.

The camera is given by its IP; the script finds the NVR channel for it. Each
NVR recording segment that overlaps the window is saved whole, as its own
file named after the segment's real start and end (the NVR keeps ~33 min,
~1 GB segments), the same way the NVR itself organises them.

The password comes from NVR_PASS, from --env-file (WONDERMEET_NVR_PASSWORD),
or is asked for in the terminal. It is never printed or written anywhere.

Example (one hour, camera 192.168.1.75):
  python scripts\\download_hik_record.py --camera 192.168.1.75 --start "2026-12-16 16:30" --end "2026-12-16 17:30"

The NVR sends Hikvision PS streams with G.711 A-law audio, which ordinary
players play without sound. Each download is converted with ffmpeg into a
standard MP4: video copied unchanged, audio converted to AAC, so it plays with
sound anywhere. ffmpeg is found on PATH or in the winget install folder
(winget install Gyan.FFmpeg); --ffmpeg gives its path. --keep-raw also keeps
the NVR's original file (.hik).

--merge joins the window into one MP4 instead, cut to the exact start and end
(to the nearest keyframe). The NVR segments are downloaded first (.hik, reused
if the run is repeated) and deleted after a successful merge unless --keep-raw.
"""

import argparse
import datetime as dt
import getpass
import json
import os
import shutil
import subprocess
import sys
import time
import uuid
import xml.etree.ElementTree as ET
from pathlib import Path
from xml.sax.saxutils import escape

import httpx

FMT = '%Y-%m-%dT%H:%M:%SZ'  # Hikvision treats this as NVR local time


class AuthFailed(Exception):
    pass


def parse_xml(text: str) -> ET.Element:
    root = ET.fromstring(text.encode('utf-8'))
    for el in root.iter():
        if isinstance(el.tag, str) and '}' in el.tag:
            el.tag = el.tag.split('}', 1)[1]
    return root


def txt(el, path, default=''):
    found = el.find(path) if el is not None else None
    return found.text.strip() if found is not None and found.text else default


def check(response: httpx.Response) -> httpx.Response:
    if response.status_code == 401:
        detail = ''
        try:
            root = parse_xml(response.text)
            detail = '，'.join(f'{t}={txt(root, ".//" + t)}' for t in ('lockStatus', 'unlockTime', 'retryLoginTime') if txt(root, './/' + t))
        except ET.ParseError:
            pass
        raise AuthFailed(f'录像机账号或密码错误 {detail}'.strip())
    return response


def parse_time(value: str) -> dt.datetime:
    for fmt in ('%Y-%m-%d %H:%M:%S', '%Y-%m-%d %H:%M', '%Y-%m-%dT%H:%M:%S', '%Y-%m-%dT%H:%M'):
        try:
            return dt.datetime.strptime(value, fmt)
        except ValueError:
            pass
    raise SystemExit(f'时间格式不对：{value}（例：2026-12-16 16:30）')


def nvr_time(value: str) -> dt.datetime:
    return dt.datetime.strptime(value[:19], '%Y-%m-%dT%H:%M:%S')


def password_from(env_file: str | None) -> str:
    if os.environ.get('NVR_PASS'):
        return os.environ['NVR_PASS']
    if env_file:
        for line in Path(env_file).read_text(encoding='utf-8-sig').splitlines():
            if line.strip().startswith('WONDERMEET_NVR_PASSWORD='):
                value = line.split('=', 1)[1].strip()
                if len(value) >= 2 and value[0] == value[-1] and value[0] in '"\'':
                    value = value[1:-1]
                if value:
                    return value
        print(f'{env_file} 里没有 WONDERMEET_NVR_PASSWORD，改为手动输入')
    return getpass.getpass('录像机密码（输入时不显示）：')


def find_channel(client, base, camera_ip: str) -> int:
    response = check(client.get(base + '/ISAPI/ContentMgmt/InputProxy/channels'))
    response.raise_for_status()
    for ch in parse_xml(response.text).findall('.//InputProxyChannel'):
        if txt(ch, 'sourceInputPortDescriptor/ipAddress') == camera_ip:
            return int(txt(ch, 'id'))
    raise SystemExit(f'录像机里没有 IP 为 {camera_ip} 的摄像头')


def search(client, base, track: str, start: dt.datetime, end: dt.datetime) -> list[dict]:
    search_id = str(uuid.uuid4()).upper()
    position, found = 0, []
    while True:
        body = f'''<?xml version="1.0" encoding="UTF-8"?>
<CMSearchDescription version="1.0" xmlns="http://www.isapi.org/ver20/XMLSchema">
  <searchID>{search_id}</searchID>
  <trackList><trackID>{track}</trackID></trackList>
  <timeSpanList><timeSpan><startTime>{start.strftime(FMT)}</startTime><endTime>{end.strftime(FMT)}</endTime></timeSpan></timeSpanList>
  <maxResults>50</maxResults>
  <searchResultPostion>{position}</searchResultPostion>
  <metadataList><metadataDescriptor>//recordType.meta.std-cgi.com</metadataDescriptor></metadataList>
</CMSearchDescription>'''
        response = check(client.post(base + '/ISAPI/ContentMgmt/search', content=body,
                                     headers={'Content-Type': 'application/xml'}))
        if response.status_code != 200:
            raise SystemExit(f'录像搜索失败 HTTP {response.status_code}：{" ".join(response.text.split())[:200]}')
        root = parse_xml(response.text)
        items = root.findall('.//searchMatchItem')
        for item in items:
            found.append({
                'start': nvr_time(txt(item, './/startTime')),
                'end': nvr_time(txt(item, './/endTime')),
                'uri': txt(item, './/playbackURI'),
            })
        position += len(items)
        if txt(root, 'responseStatusStrg') != 'MORE' or not items:
            return found


def find_ffmpeg(given: str | None) -> Path | None:
    if given:
        return Path(given) if Path(given).is_file() else None
    found = shutil.which('ffmpeg')
    if found:
        return Path(found)
    local = Path(os.environ.get('LOCALAPPDATA', ''))
    candidates = [local / 'Microsoft/WinGet/Links/ffmpeg.exe',
                  *sorted((local / 'Microsoft/WinGet/Packages').glob('Gyan.FFmpeg*/*/bin/ffmpeg.exe'))]
    return next((c for c in candidates if c.is_file()), None)


def probe(ffmpeg: Path, path: Path) -> dict:
    ffprobe = ffmpeg.with_name('ffprobe' + ffmpeg.suffix)
    result = subprocess.run([str(ffprobe), '-v', 'error', '-show_entries', 'stream=codec_type,codec_name,duration',
                             '-of', 'json', str(path)], capture_output=True, text=True)
    streams = json.loads(result.stdout or '{}').get('streams', [])
    return {s['codec_type']: s for s in streams if s.get('codec_type') in ('video', 'audio')}


def start_time(ffmpeg: Path, path: Path) -> float:
    ffprobe = ffmpeg.with_name('ffprobe' + ffmpeg.suffix)
    result = subprocess.run([str(ffprobe), '-v', 'error', '-show_entries', 'format=start_time',
                             '-of', 'json', str(path)], capture_output=True, text=True)
    return float(json.loads(result.stdout or '{}').get('format', {}).get('start_time') or 0)


def to_mp4(ffmpeg: Path, raw: Path, target: Path, input_args: list[str] | None = None) -> str:
    """Copy the video, convert G.711 audio to AAC. Returns a short description."""
    source = probe(ffmpeg, raw)
    if 'video' not in source:
        raise RuntimeError('录像文件里找不到视频')
    partial = target.with_name(target.stem + '.part.mp4')
    command = [str(ffmpeg), '-hide_banner', '-loglevel', 'error', '-y', '-fflags', '+genpts',
               *(input_args or ['-i', str(raw)]),
               '-map', '0:v:0', '-map', '0:a:0?', '-c:v', 'copy']
    if source['video'].get('codec_name') == 'hevc':
        command += ['-tag:v', 'hvc1']
    command += ['-c:a', 'aac', '-b:a', '64k', '-ar', '16000', '-movflags', '+faststart', str(partial)]
    result = subprocess.run(command, capture_output=True, text=True)
    if result.returncode != 0:
        partial.unlink(missing_ok=True)
        raise RuntimeError('ffmpeg 转换失败：' + ' '.join(result.stderr.split())[-200:])
    made = probe(ffmpeg, partial)
    if 'video' not in made or ('audio' in source and 'audio' not in made):
        partial.unlink(missing_ok=True)
        raise RuntimeError('转换结果缺少视频或声音')
    partial.replace(target)
    minutes = float(made['video'].get('duration') or 0) / 60
    sound = 'AAC 声音' if 'audio' in made else '原录像没有声音'
    return f'{made["video"].get("codec_name", "?").upper()} 视频 + {sound}，{minutes:.1f} 分钟'


def merge_mp4(ffmpeg: Path, parts: list[tuple[Path, float | None, float | None]], target: Path) -> str:
    """Join NVR files into one MP4. Each part is (file, cut-in seconds, cut-out seconds) from its own start."""
    listing = target.with_name(target.stem + '.concat.txt')
    lines = ['ffconcat version 1.0']
    for raw, cut_in, cut_out in parts:
        base = start_time(ffmpeg, raw)  # concat in/out points are in the file's own timestamps
        lines.append("file '" + str(raw.resolve()).replace('\\', '/').replace("'", "'\\''") + "'")
        if cut_in:
            lines.append(f'inpoint {base + cut_in:.3f}')
        if cut_out is not None:
            lines.append(f'outpoint {base + cut_out:.3f}')
    listing.write_text('\n'.join(lines) + '\n', encoding='utf-8')
    try:
        return to_mp4(ffmpeg, parts[0][0], target, ['-f', 'concat', '-safe', '0', '-i', str(listing)])
    finally:
        listing.unlink(missing_ok=True)


def download(client, base, uri: str, target: Path) -> int:
    body = (f'<?xml version="1.0" encoding="UTF-8"?><downloadRequest version="1.0" '
            f'xmlns="http://www.isapi.org/ver20/XMLSchema"><playbackURI>{escape(uri)}</playbackURI></downloadRequest>')
    partial = target.with_suffix(target.suffix + '.part')
    size, last = 0, 0.0
    started = time.monotonic()
    with client.stream('GET', base + '/ISAPI/ContentMgmt/download', content=body,
                       headers={'Content-Type': 'application/xml'}) as response:
        check(response)
        if response.status_code != 200:
            response.read()
            raise RuntimeError(f'HTTP {response.status_code}：{" ".join(response.text.split())[:160]}')
        if 'xml' in response.headers.get('content-type', ''):
            response.read()
            raise RuntimeError(f'录像机返回错误：{" ".join(response.text.split())[:160]}')
        with open(partial, 'wb') as fh:
            for chunk in response.iter_bytes(1 << 20):
                fh.write(chunk)
                size += len(chunk)
                now = time.monotonic()
                if now - last > 1:
                    last = now
                    speed = size / max(now - started, 0.1) / 1048576
                    print(f'\r    已下载 {size / 1048576:,.0f} MB（{speed:.1f} MB/s）', end='', flush=True)
    print(f'\r    已下载 {size / 1048576:,.1f} MB，用时 {time.monotonic() - started:.0f} 秒        ')
    if size == 0:
        partial.unlink(missing_ok=True)
        raise RuntimeError('录像机返回了空文件')
    partial.replace(target)
    return size


def main() -> int:
    parser = argparse.ArgumentParser(description='从海康录像机下载某路摄像头某时段的录像（只读）')
    parser.add_argument('--nvr', default='192.168.1.120', help='录像机 IP，默认 192.168.1.120')
    parser.add_argument('--port', type=int, default=80)
    parser.add_argument('--user', default=os.environ.get('NVR_USER', 'admin'))
    parser.add_argument('--camera', required=True, help='摄像头 IP，例如 192.168.1.75')
    parser.add_argument('--start', required=True, help='开始时间（录像机时间），例 "2026-12-16 16:30"')
    parser.add_argument('--end', required=True, help='结束时间（录像机时间），例 "2026-12-16 17:30"')
    parser.add_argument('--stream', choices=['main', 'sub'], default='main', help='main=主码流（默认），sub=子码流（需录像机录了子码流）')
    parser.add_argument('--out', default='recordings', help='保存目录，默认当前目录下的 recordings')
    parser.add_argument('--env-file', help='从这个 .env 读取 WONDERMEET_NVR_PASSWORD')
    parser.add_argument('--list-only', action='store_true', help='只列出录像段，不下载')
    parser.add_argument('--ffmpeg', help='ffmpeg.exe 路径（默认自动查找）')
    parser.add_argument('--keep-raw', action='store_true', help='同时保留录像机原始文件（.hik）')
    parser.add_argument('--merge', action='store_true', help='把整个时段合成一个 MP4，并剪到所选的开始和结束时间')
    args = parser.parse_args()

    start, end = parse_time(args.start), parse_time(args.end)
    if end <= start:
        raise SystemExit('结束时间必须晚于开始时间')
    base = f'http://{args.nvr}' + (f':{args.port}' if args.port != 80 else '')
    auth = httpx.DigestAuth(args.user, password_from(args.env_file))
    out = Path(args.out)
    ffmpeg = None if args.list_only else find_ffmpeg(args.ffmpeg)
    if not args.list_only and ffmpeg is None:
        raise SystemExit('找不到 ffmpeg，无法转成带声音的 MP4。先安装：winget install Gyan.FFmpeg，或用 --ffmpeg 指定路径')

    with httpx.Client(auth=auth, timeout=httpx.Timeout(30.0, read=120.0), trust_env=False) as client:
        try:
            channel = find_channel(client, base, args.camera)
            track = f'{channel}{"01" if args.stream == "main" else "02"}'
            print(f'摄像头 {args.camera} = 录像机通道 D{channel}，轨道 {track}（{"主" if args.stream == "main" else "子"}码流）')
            print(f'时段（录像机时间）：{start:%Y-%m-%d %H:%M:%S} → {end:%Y-%m-%d %H:%M:%S}')
            segments = search(client, base, track, start, end)
            if not segments:
                print('这个时段没有录像。')
                return 1
            covered = 0.0
            print(f'找到 {len(segments)} 段录像：')
            for i, seg in enumerate(segments, 1):
                s, e = max(seg['start'], start), min(seg['end'], end)
                covered += max((e - s).total_seconds(), 0)
                print(f'  {i}. {seg["start"]:%H:%M:%S} → {seg["end"]:%H:%M:%S}（本次取 {s:%H:%M:%S} → {e:%H:%M:%S}）')
            total = (end - start).total_seconds()
            print(f'覆盖 {covered / 60:.0f} / {total / 60:.0f} 分钟' + ('（中间有缺口：那段时间没录像）' if covered + 5 < total else ''))
            if args.list_only:
                return 0

            out.mkdir(parents=True, exist_ok=True)
            saved, failed, raws = [], 0, []
            for i, seg in enumerate(segments, 1):
                stem = f'{args.camera.replace(".", "-")}_D{channel}_{seg["start"]:%Y%m%d_%H%M%S}-{seg["end"]:%H%M%S}'
                target, raw = out / (stem + '.mp4'), out / (stem + '.hik')
                label = f'[{i}/{len(segments)}] {seg["start"]:%m-%d %H:%M:%S} → {seg["end"]:%H:%M:%S}'
                if args.merge:
                    if raw.exists():
                        print(f'  {label} 使用已下载的原始文件')
                    else:
                        print(f'  {label} 下载整段')
                        try:
                            download(client, base, seg['uri'], raw)
                        except (RuntimeError, httpx.HTTPError) as exc:
                            print(f'    失败：{exc}')
                            failed += 1
                            continue
                    cut_in = max((start - seg['start']).total_seconds(), 0)
                    cut_out = (end - seg['start']).total_seconds() if end < seg['end'] else None
                    raws.append((raw, cut_in, cut_out))
                    continue
                if target.exists():
                    print(f'  {label} 已存在，跳过：{target}')
                    saved.append(target)
                    continue
                try:
                    if raw.exists():
                        print(f'  {label} 使用已下载的原始文件')
                    else:
                        print(f'  {label} 下载整段')
                        download(client, base, seg['uri'], raw)
                    print('    转成带声音的 MP4 …', end='', flush=True)
                    print('\r    ' + to_mp4(ffmpeg, raw, target) + '          ')
                except (RuntimeError, httpx.HTTPError) as exc:
                    print(f'\n    失败：{exc}')
                    failed += 1
                    continue
                if not args.keep_raw:
                    raw.unlink(missing_ok=True)
                saved.append(target)
            if args.merge:
                if failed:
                    print(f'\n有 {failed} 段没下载成功，先不合成。已下载的原始文件留在 {out.resolve()}，再跑一次会接着下载。')
                    return 1
                merged = out / f'{args.camera.replace(".", "-")}_D{channel}_{start:%Y%m%d_%H%M%S}-{end:%Y%m%d_%H%M%S}.mp4'
                print(f'\n合成一个 MP4（{len(raws)} 段）…')
                try:
                    print('  ' + merge_mp4(ffmpeg, raws, merged))
                except RuntimeError as exc:
                    print(f'  合成失败：{exc}。原始文件留在 {out.resolve()}')
                    return 1
                if not args.keep_raw:
                    for raw, _, _ in raws:
                        raw.unlink(missing_ok=True)
                saved.append(merged)
        except AuthFailed as exc:
            print(f'登录失败，已停止：{exc}')
            return 2
        except httpx.HTTPError as exc:
            print(f'连接录像机失败：{type(exc).__name__}: {exc}')
            return 1

    print(f'\n完成：保存 {len(saved)} 个文件，失败 {failed} 个。目录：{out.resolve()}')
    for path in saved:
        print(f'  {path.resolve()}  {path.stat().st_size / 1048576:,.1f} MB')
    if args.merge:
        print('合成的影片从所选开始时间起播（误差在一个关键帧内）。时段里录像机没录的部分会直接跳过。')
    else:
        print('每个文件是录像机的一整段（可能比所选时段长），按文件名里的时间对照。')
    return 1 if failed else 0


if __name__ == '__main__':
    sys.exit(main())
