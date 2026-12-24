"""編集台の下ごしらえ: 素材のフォルダーを読み、画面で再生できる軽い版と、動き・音の印を作る。

使い方: python3 ingest.py <素材のフォルダー> <作業フォルダー>
- 素材は読むだけ（書かない・動かさない・名前を変えない）。素材と作業フォルダーを入れ子にしない。
- 並びはファイル名の順（Finder と同じく、数字は数として比べる）。
- 同じ素材（名前・大きさ・更新時刻が同じ）なら作り直さない。
出す物: <作業フォルダー>/proxy/<名前>.mp4（縦540・30コマ/秒）、poster/<名前>.jpg、index.json
"""
import json
import os
import re
import subprocess
import sys

from sequence import Unsupported
from tracks import MOV_FLAGS, STRIP, select_tracks

STEP = 0.25  # 動きと音の印の刻み（秒）
EXT = ('.mov', '.mp4', '.m4v')


def natural(s):
    return [int(t) if t.isdigit() else t.lower() for t in re.split(r'(\d+)', s)]


def run(cmd, **kw):
    return subprocess.run(cmd, check=True, capture_output=True, text=True, **kw)


def probe(path):
    out = run(['ffprobe', '-v', 'error', '-protocol_whitelist', 'file', '-show_entries',
               'stream=codec_type,channels,width,height,r_frame_rate,duration:stream_disposition=attached_pic,timed_thumbnails:stream_side_data=rotation:format=duration',
               '-of', 'json', path]).stdout
    j = json.loads(out)
    st, audio = select_tracks(j['streams'])
    n, d = st['r_frame_rate'].split('/')
    rot = 0
    for sd in st.get('side_data_list', []):
        rot = int(sd.get('rotation', 0) or 0)
    w, h = st['width'], st['height']
    if abs(rot) in (90, 270):
        w, h = h, w
    return {'dur': round(float(st.get('duration', j['format'].get('duration'))), 3),
            'w': w, 'h': h, 'fps': round(int(n) / int(d), 3), 'audio_track': audio is not None}


def make_proxy(src, dst, audio):
    cmd = ['ffmpeg', '-nostdin', '-v', 'error', '-y', '-protocol_whitelist', 'file', '-i', src, '-map', '0:v:0']
    if audio:
        cmd += ['-map', '0:a:0', '-c:a', 'aac', '-b:a', '96k', '-ac', '2']
    cmd += [*MOV_FLAGS, '-vf', 'scale=-2:540,fps=30,sidedata=mode=delete', '-c:v', 'libx264', '-preset', 'veryfast', '-crf', '23', '-g', '15',
            '-pix_fmt', 'yuv420p', '-movflags', '+faststart', dst + '.tmp.mp4']
    subprocess.run(cmd, check=True)
    os.replace(dst + '.tmp.mp4', dst)


def curve_motion(proxy):
    """コマどうしの差の平均（0〜255）を STEP ごとに。"""
    vf = f'fps={1 / STEP},scale=160:90,format=gray,tblend=all_mode=difference,signalstats,metadata=print:key=lavfi.signalstats.YAVG:file=-'
    out = run(['ffmpeg', '-v', 'error', '-i', proxy, '-an', '-vf', vf, '-f', 'null', '-']).stdout
    return [round(float(m), 2) for m in re.findall(r'YAVG=([\d.]+)', out)]


def curve_audio(proxy):
    """音の大きさ（dB、RMS）を STEP ごとに。"""
    n = int(48000 * STEP)
    af = f'aresample=48000,asetnsamples=n={n}:p=0,astats=metadata=1:reset=1,ametadata=print:key=lavfi.astats.Overall.RMS_level:file=-'
    out = run(['ffmpeg', '-v', 'error', '-i', proxy, '-vn', '-af', af, '-f', 'null', '-']).stdout
    vals = []
    for m in re.findall(r'RMS_level=(-?[\d.]+|-inf|nan)', out):
        vals.append(-90.0 if m in ('-inf', 'nan') else max(-90.0, round(float(m), 1)))
    return vals


def main(src_dir, work):
    if not os.path.isdir(src_dir):
        sys.exit('素材フォルダーが見つかりません。')
    src_dir = os.path.realpath(src_dir)
    work = os.path.realpath(work)
    if os.path.commonpath([src_dir, work]) in (src_dir, work):
        sys.exit('素材と作業フォルダーは互いに独立した場所にしてください。')
    for child in ('proxy', 'poster', 'index.json', 'index.json.tmp'):
        if os.path.islink(os.path.join(work, child)):
            sys.exit('作業フォルダー内の出力先にシンボリックリンクがあります。')
    idx_path = f'{work}/index.json'
    old = {}
    if os.path.exists(idx_path):
        with open(idx_path, encoding='utf-8') as stream:
            previous = json.load(stream)
        if previous['source_dir'] != src_dir:
            sys.exit('別の素材フォルダーの作業データです。新規の作業フォルダーを指定してください。')
        old = {c['name']: c for c in previous['clips']}
    os.makedirs(f'{work}/proxy', exist_ok=True)
    os.makedirs(f'{work}/poster', exist_ok=True)
    names = sorted([f for f in os.listdir(src_dir) if f.lower().endswith(EXT) and not f.startswith('.')], key=natural)
    clips = []
    for i, name in enumerate(names, 1):
        src = f'{src_dir}/{name}'
        st = os.stat(src)
        key = f'{st.st_size}:{st.st_mtime_ns}'
        stem = name  # Keep the extension so A.mov and A.mp4 have distinct previews.
        proxy = f'{work}/proxy/{stem}.mp4'
        poster = f'{work}/poster/{stem}.jpg'
        if any(os.path.islink(p) for p in (proxy, proxy + '.tmp.mp4', poster)):
            sys.exit('出力先にシンボリックリンクがあります。')
        c = old.get(name)
        if (c and c.get('key') == key and os.path.exists(proxy) and os.path.exists(poster)
                and c.get('step') == STEP and c.get('proxy_version') == 2):
            clips.append(c)
            print(f'[{i}/{len(names)}] {name} そのまま', flush=True)
            continue
        try:
            info = probe(src)
        except Unsupported as exc:
            sys.exit(f'{name}: {exc}')
        audio = info['audio_track']
        make_proxy(src, proxy, audio)
        subprocess.run(['ffmpeg', '-v', 'error', '-y', '-ss', str(min(1.0, info['dur'] / 2)), '-i', proxy, '-frames:v', '1',
                        '-map', '0:v:0', *STRIP, '-vf', 'scale=-2:180,sidedata=mode=delete', '-q:v', '4', poster], check=True)
        c = {'name': name, 'key': key, 'step': STEP, **info, 'proxy_version': 2,
             'proxy': f'proxy/{stem}.mp4', 'poster': f'poster/{stem}.jpg',
             'motion': curve_motion(proxy), 'audio': curve_audio(proxy) if audio else []}
        clips.append(c)
        print(f'[{i}/{len(names)}] {name} {info["dur"]}秒 {info["w"]}x{info["h"]} {info["fps"]}コマ/秒', flush=True)
        with open(idx_path + '.tmp', 'w', encoding='utf-8') as stream:
            json.dump({'source_dir': src_dir, 'step': STEP, 'clips': clips + [old[n] for n in names[i:] if n in old]}, stream, ensure_ascii=False)
        os.replace(idx_path + '.tmp', idx_path)
    with open(idx_path + '.tmp', 'w', encoding='utf-8') as stream:
        json.dump({'source_dir': src_dir, 'step': STEP, 'clips': clips}, stream, ensure_ascii=False)
    os.replace(idx_path + '.tmp', idx_path)
    total = sum(c['dur'] for c in clips)
    print(f'済み: {len(clips)}本、合計 {int(total // 60)}分{int(total % 60)}秒 → {idx_path}')


if __name__ == '__main__':
    import argparse
    parser = argparse.ArgumentParser(description='Video Edit Desk — プレビューの準備')
    parser.add_argument('source', help='動画素材のフォルダー')
    parser.add_argument('workspace', help='素材とは別の作業フォルダー')
    args = parser.parse_args()
    main(args.source, args.workspace)
