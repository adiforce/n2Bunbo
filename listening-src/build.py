# -*- coding: utf-8 -*-
"""N2 聽力頁建置：data.py -> 每句 MP3（edge-tts）-> listening.html
用法：SSL_CERT_FILE=/root/.ccr/ca-bundle.crt python3 build.py
需要：pip install edge-tts pykakasi，且 ffmpeg / ffprobe 可用。
"""
import asyncio, hashlib, json, os, re, subprocess, sys
import edge_tts, pykakasi
from data import Q

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
AUD = os.path.join(ROOT, 'audio')
TMP = '/tmp/n2listen'
os.makedirs(AUD, exist_ok=True); os.makedirs(TMP, exist_ok=True)
PROXY = os.environ.get('HTTPS_PROXY')

# 已確認的設定：Nanami 女 / Keita 男，語速 +10%；旁白用 Nanami 音高略低以便區分
VOICE = {'F': ('ja-JP-NanamiNeural', '+10%', '+0Hz'),
         'M': ('ja-JP-KeitaNeural', '+10%', '+0Hz'),
         'N': ('ja-JP-NanamiNeural', '+10%', '-4Hz'),
         # 統合理解要三人對話／另一位播報員：同一個語音改音高區分
         'W': ('ja-JP-NanamiNeural', '+10%', '+25Hz'),
         'K': ('ja-JP-KeitaNeural', '+5%', '-12Hz')}
DEFAULT_MPS = 6.0

KKS = pykakasi.kakasi()
SMALL = set('ャュョァィゥェォヮ')
MARK = re.compile(r'\{\{(.+?)\|(.+?)\}\}')
CACHE_F = os.path.join(AUD, '_meta.json')
CACHE = json.load(open(CACHE_F)) if os.path.exists(CACHE_F) else {}
PENDING = {}   # name -> (spk, text)

def surface(t): return MARK.sub(lambda m: m.group(1), t)
def disp(t):
    t = t.replace('&', '&amp;').replace('<', '&lt;')
    return MARK.sub(lambda m: f'<span class="ctr">{m.group(1)}<small>＝{m.group(2)}</small></span>', t)
def kana(t): return ''.join(x['kana'] for x in KKS.convert(t))
def mora(t):
    k = kana(t)
    return sum(1 for c in k if ('ァ' <= c <= 'ヶ' or c == 'ー') and c not in SMALL)

# TTS 讀音修正（只影響發音，不影響畫面）
FIX = [('十分ぐらい', 'じゅっぷんぐらい'), ('一日中', 'いちにちじゅう'), ('一人暮らし', 'ひとりぐらし'),
       ('実家', 'じっか'), ('今夜中', 'こんやじゅう'), ('出張', 'しゅっちょう'),
       ('最初の十分', 'さいしょのじゅっぷん'), ('口数', 'くちかず'), ('今日中', 'きょうじゅう'), ('林様', 'はやしさま'),
       ('林ですが', 'はやしですが'), ('質問1', 'しつもんいち'), ('質問2', 'しつもんに'), ('今週中', 'こんしゅうちゅう'), ('一人五万円', 'ひとりごまんえん'),
       ('毎日十分くらい', 'まいにちじゅっぷんくらい'), ('一日十分だけ', 'いちにちじゅっぷんだけ'), ('十分なら、どんなに', 'じゅっぷんなら、どんなに'),
       ('バスで十分', 'バスでじゅっぷん'), ('歩いて十分', 'あるいてじゅっぷん'), ('一枠', 'ひとわく'), ('健太君', 'けんたくん'),
       ('起こり得る', 'おこりうる')]
def say(s):
    for a, b in FIX: s = s.replace(a, b)
    return s

NUMKANA = ['', 'いち', 'に', 'さん', 'よん', 'ご', 'ろく', 'なな', 'はち', 'きゅう', 'じゅう']
def num_say(n):
    if n <= 10: return NUMKANA[n]
    if n < 20: return 'じゅう' + NUMKANA[n - 10]
    return 'にじゅう' + (NUMKANA[n - 20] if n > 20 else '')

def line(spk, t, zh='', speak=None):
    s = surface(t); sy = speak or say(s)
    h = hashlib.md5(f'{spk}|{sy}'.encode()).hexdigest()[:12]
    name = f'{h}.mp3'
    PENDING[name] = (spk, sy)
    return {'s': spk, 't': s, 'h': disp(t), 'z': zh, 'm': mora(sy), 'a': 'audio/' + name, '_n': name}

async def synth_one(sem, name, spk, text):
    voice, rate, pitch = VOICE[spk]
    raw = f'{TMP}/{name}.raw.mp3'
    async with sem:
        for attempt in range(4):
            try:
                await edge_tts.Communicate(text, voice, rate=rate, pitch=pitch, proxy=PROXY).save(raw)
                break
            except Exception as e:
                if attempt == 3: raise
                await asyncio.sleep(1.5 * (attempt + 1))
    out = f'{AUD}/{name}'
    # 去掉頭尾靜音後轉成小檔
    subprocess.run(['ffmpeg', '-y', '-loglevel', 'error', '-i', raw, '-af',
                    'silenceremove=1:0:-45dB,areverse,silenceremove=1:0:-45dB,areverse',
                    '-ac', '1', '-ar', '24000', '-b:a', '40k', out], check=True)
    dur = float(subprocess.check_output(['ffprobe', '-v', 'error', '-show_entries', 'format=duration',
                                         '-of', 'csv=p=0', out]).decode().strip())
    m = mora(text)
    CACHE[name] = round(m / dur, 2) if m >= 4 and dur > 0 else DEFAULT_MPS
    os.remove(raw)

async def synth_all():
    todo = [(n, s, t) for n, (s, t) in PENDING.items() if not (n in CACHE and os.path.exists(f'{AUD}/{n}'))]
    print('to synthesize:', len(todo), 'of', len(PENDING))
    sem = asyncio.Semaphore(3)
    await asyncio.gather(*[synth_one(sem, n, s, t) for n, s, t in todo])

def build_set(qs, target):
    out = []; cnt = {}
    for qi, q in enumerate(qs):
        q = dict(q)
        key = 'choices' if q.get('choices') else 'opts'
        if target[qi] is not None:
            arr = list(q[key]); right = arr.pop(q['answer']); arr.insert(target[qi], right)
            q[key] = arr; q['answer'] = target[qi]
        t = q['type']
        if q.get('sub') != '質問2': cnt[t] = cnt.get(t, 0) + 1
        n = cnt[t]
        o = {'type': t, 'answer': q['answer'], 'explain': q['explain'],
             'label': f"{n} 番" + (f"　{q['sub']}" if q.get('sub') else '')}
        o['no'] = line('N', f'{n}番。', speak=f'{num_say(n)}ばん。')
        o['intro'] = line('N', q['intro']) if q.get('intro') else None
        o['lines'] = [line(*l) for l in q['lines']]
        o['question'] = line('N', q['question']) if q.get('question') else None
        o['choices'] = q.get('choices')
        o['opts'] = [line(*l) for l in q.get('opts', [])] or None
        out.append(o)
    return out

# 每題正確答案的位置（打散，避免都在同一個位置）
TARGET = [1, 3, 0, 2, 1,           # 問題1 課題理解
          2, 0, 3, 1, 2, 0,        # 問題2 ポイント理解
          3, 0, 2, 1, 2,           # 問題3 概要理解
          1, 0, 2, 2, 0, 1, 2, 0, 1, 0, 2, 1,   # 問題4 即時応答
          3, 1, None, None]        # 問題5 統合理解（3番固定）
assert len(TARGET) == len(Q), (len(TARGET), len(Q))

import importlib, random
def auto_target(qs, seed):
    rnd = random.Random(seed); out = []
    for q in qs:
        if q.get('sub'): out.append(None); continue
        n = len(q.get('choices') or q.get('opts'))
        out.append(rnd.randrange(n))
    return out

sets = [{'name': '第1回', 'qs': build_set(Q, TARGET)}]
for r in range(2, 6):
    try: m = importlib.import_module(f'data{r}')
    except ModuleNotFoundError: continue
    assert len(m.Q) == 32, (r, len(m.Q))
    sets.append({'name': f'第{r}回', 'qs': build_set(m.Q, auto_target(m.Q, 1000 + r))})
nums = [line('N', t, speak=t) for t in ['いち。', 'に。', 'さん。', 'よん。']]

asyncio.run(synth_all())
json.dump(CACHE, open(CACHE_F, 'w'))

def finish(o):
    if isinstance(o, dict):
        n = o.pop('_n', None)
        if n: o['nm'] = CACHE[n]
        for v in o.values(): finish(v)
    elif isinstance(o, list):
        for v in o: finish(v)
finish(sets); finish(nums)

tpl = open(f'{HERE}/template.html', encoding='utf-8').read()
html = tpl.replace('/*DATA*/[]', json.dumps(sets, ensure_ascii=False)).replace('/*NUMS*/[]', json.dumps(nums, ensure_ascii=False))
open(f'{ROOT}/listening.html', 'w', encoding='utf-8').write(html)

# 清掉這回沒用到的舊音檔
used = set(PENDING) | {'_meta.json'}
for f in os.listdir(AUD):
    if f not in used: os.remove(f'{AUD}/{f}')
print('sets', [len(s['qs']) for s in sets], 'audio', len(PENDING))
