"""CHANGES 2026-11-29: if Instagram can't fetch a reel from its URL (error 2207052, 025 failed at 13:00 on 29 Nov) it retries once after 60 s,
then uploads the file directly without trending music, so a reel is never stuck.
CHANGES 2026-11-28: one block per day now keys off the first reel posted TODAY. The old rule looked at the date each block first started,
so block 4 (whose first reels were test posts on 27 Nov) let block 5 start early on 28 Nov.
CHANGES 2026-11-27 (c): music filter now also skips tracks with swear words in the title (first working test picked one).
CHANGES 2026-11-27 (b): reels with music now sent by public video_url instead of resumable upload (music was still ignored).
CHANGES 2026-11-27: trending music now via a Facebook Login token; video_volume 0 -> 1 (Meta only accepts 1-100, so 0 may have made Instagram drop the song).
Mayfair Math auto-poster: posts the next unfinished block from blocks.csv to Instagram via the official API.
Runs on GitHub Actions. Secrets: IG_TOKEN (system-user token), IG_USER_ID (Instagram account ID).
Usage: python post.py check   -> verify token, account and publishing limit (posts nothing)
       python post.py post    -> post ONE reel: the next part of today's block (hourly 08:00-15:00 Perth, one block per day)
       python post.py test FILE.mp4 -> post one specific queue file (for a first test)
       python post.py carousel [FOLDER] -> post the next carousel that is due (or one named folder)
       python post.py audio   -> list Instagram's trending music (posts nothing), saved to audio_trending.json
Trending music on reels: set the repository variable USE_IG_AUDIO = 1 (falls back to the video's own music if Instagram refuses).
Filters skip Christmas/holiday, religious and slow tracks by keyword; add any title, artist or audio_id to music_veto.txt (one per line) to never use it.
Carousels: carousels.csv (after_block,folder,carousel_name[,post_date YYYY-MM-DD]) + carousels/<folder>/slide01.jpg ... slide10.jpg + caption.txt.
A carousel with a post_date is due from midday on that date. Otherwise it is due once every reel in its after_block was posted on an EARLIER day (Perth time), so it goes out at
midday the day after its reels. One carousel per run. Needs a public repo (Instagram fetches the JPEGs by URL)."""
import csv, os, sys, time, json, datetime, urllib.request, urllib.parse, urllib.error

VER = os.environ.get('GRAPH_VERSION', 'v25.0'); G = f'https://graph.facebook.com/{VER}'
TOKEN = os.environ.get('IG_TOKEN', '').strip(); IGID = os.environ.get('IG_USER_ID', '').strip()
COVER_BASE = os.environ.get('COVER_BASE_URL', '').strip()      # e.g. https://raw.githubusercontent.com/<you>/<repo>/main/covers/  (public repo only)
CAR_BASE = os.environ.get('CAROUSEL_BASE_URL', '').strip() or COVER_BASE.replace('/covers/', '/carousels/')
QUEUE_BASE = COVER_BASE.replace('/covers/', '/queue/') if COVER_BASE else ''   # public URL of queue/ (reels with music are sent by URL, like Meta's own example)
LOG = 'posted.csv'; PERTH = datetime.timezone(datetime.timedelta(hours=8))

def req(method, url, params=None, data=None, headers=None):
    params = dict(params or {}); headers = dict(headers or {})
    if 'Authorization' not in headers: params['access_token'] = TOKEN
    if method == 'GET': url += '?' + urllib.parse.urlencode(params); body = None
    elif data is None: body = urllib.parse.urlencode(params).encode()
    else: url += '?' + urllib.parse.urlencode(params) if params else ''; body = data
    r = urllib.request.Request(url, data=body, method=method, headers=headers)
    try:
        with urllib.request.urlopen(r, timeout=300) as f: return json.loads(f.read() or b'{}')
    except urllib.error.HTTPError as e:
        msg = e.read().decode(errors='replace'); raise RuntimeError(f'{method} {url.split("?")[0]} -> {e.code}: {msg}')

BUSINESS_ID = os.environ.get('BUSINESS_ID', '2181762142082848')   # Meta business portfolio "Adam Lichtman" (not a secret)

def discover():
    """Print every Instagram account this token can see, with its ID (for the IG_USER_ID secret). Never fails."""
    found = {}
    tries = [('Instagram accounts assigned to this system user', f'{G}/me/assigned_instagram_accounts', {'fields': 'id,username'}),
             ('Pages this token can manage', f'{G}/me/accounts', {'fields': 'name,instagram_business_account{id,username}'}),
             ('Business portfolio: Instagram business accounts', f'{G}/{BUSINESS_ID}/instagram_business_accounts', {'fields': 'id,username'}),
             ('Business portfolio: owned Instagram accounts', f'{G}/{BUSINESS_ID}/owned_instagram_accounts', {'fields': 'id,username'}),
             ('Business portfolio: owned Pages', f'{G}/{BUSINESS_ID}/owned_pages', {'fields': 'name,instagram_business_account{id,username}'})]
    for label, url, p in tries:
        try:
            data = req('GET', url, p).get('data', [])
            print(f'- {label}: {len(data)} found')
            for d in data:
                ig = d.get('instagram_business_account') or (d if 'username' in d else None)
                if ig: found[ig['id']] = ig.get('username', '?'); print(f"    @{ig.get('username', '?')}  ID = {ig['id']}" + (f"  (via Page '{d['name']}')" if 'name' in d else ''))
                elif 'name' in d: print(f"    Page '{d['name']}' has no Instagram account linked")
        except Exception as e:
            print(f'- {label}: not available ({str(e)[:160]})')
    if found:
        print('\n>>> Copy the ID next to @themayfairmaths into a new repository secret called IG_USER_ID, then run check again.')
    else:
        print('\n>>> No Instagram account visible to this token. Send Claude this log (it contains no secrets).')

def check():
    assert TOKEN, 'IG_TOKEN secret is missing'
    me = req('GET', f'{G}/me', {'fields': 'id,name'}); print('Token OK, belongs to:', me)
    if not IGID:
        print('IG_USER_ID secret is missing - looking for your Instagram account ID instead:'); discover(); sys.exit(1)
    acc = req('GET', f'{G}/{IGID}', {'fields': 'id,username,media_count'}); print('Instagram account:', acc)
    lim = req('GET', f'{G}/{IGID}/content_publishing_limit', {'fields': 'quota_usage,config'}); print('Publishing limit:', lim)
    print('All good - ready to post.')

USE_IG_AUDIO = os.environ.get('USE_IG_AUDIO', '').strip() == '1'      # repo variable: 1 = put Instagram trending music on reels
def trending_audio(query=None):
    p = {'audio_type': 'music', 'user_id': IGID}
    if query: p['search_query'] = query
    return req('GET', f'{G}/ig_audio', p).get('audio', [])
BLOCK = ['christmas', 'xmas', 'santa', 'jingle', 'carol', 'holiday', 'noel', 'navidad', 'feliz', 'snow', 'wonderful time', 'mistletoe', 'sleigh', 'reindeer',
         'gurbani', 'shabad', 'nanak', 'gurpurab', 'waheguru', 'kirtan', 'bhajan', 'aarti', 'mantra', 'worship', 'hymn', 'gospel', 'praise', 'psalm', 'prayer',
         'jesus', 'lord', 'allah', 'quran', 'naat', 'nasheed', 'devotional', 'krishna', 'shiva', 'ganesh', 'hallelujah', 'amen',
         'shit', 'fuck', 'bitch', 'nigga', 'pussy', 'explicit', 'motherf',
         'slowed', 'reverb', 'sad', 'lullaby', 'sleep', 'ballad', 'acoustic', 'piano version', 'funeral', 'cry']
def skip_reason(a, used, veto):
    t = f"{a.get('title', '')} {a.get('display_artist', '')}".lower()
    if not a.get('audio_id'): return 'no id'
    if a['audio_id'] in used: return 'used recently'
    if a['audio_id'] in veto or any(v and v in t for v in veto): return 'on music_veto.txt'
    w = next((w for w in BLOCK if w in t), None)
    if w: return f'filtered ({w})'
    if (a.get('duration_in_ms') or 99999) < 20000: return 'too short'
    return ''
def pick_audio(items=None):
    """first trending track that passes the filters and wasn't used in the last 30 posts (every reel gets different music)."""
    used = set()
    if os.path.exists(LOG):
        rows = [r for r in csv.reader(open(LOG)) if len(r) > 4]; used = {r[4] for r in rows[-30:]}
    veto = {l.strip().lower() for l in open('music_veto.txt', encoding='utf-8')} - {''} if os.path.exists('music_veto.txt') else set()
    veto = {v for v in veto if not v.startswith('#')}
    for a in (trending_audio() if items is None else items):
        if not skip_reason(a, used, veto): return a
    return None
def audio_report():
    """mode 'audio': list today's trending music (posts nothing) and save it to audio_trending.json for checking."""
    try:
        items = trending_audio(); veto = set(); used = set()
        if os.path.exists('music_veto.txt'): veto = {l.strip().lower() for l in open('music_veto.txt', encoding='utf-8') if l.strip() and not l.startswith('#')}
        pick = pick_audio(items)
        out = {'ok': True, 'count': len(items), 'next_pick': pick and f"{pick.get('title')} - {pick.get('display_artist')}",
               'tracks': [dict({k: a.get(k) for k in ('audio_id', 'title', 'display_artist', 'duration_in_ms')}, skip=skip_reason(a, used, veto) or 'ok') for a in items]}
    except Exception as e: out = {'ok': False, 'error': str(e)[:600]}
    json.dump(out, open('audio_trending.json', 'w'), indent=1, ensure_ascii=False); print(json.dumps(out, indent=1, ensure_ascii=False)[:3000])

def caption_for(mp4):
    t = os.path.join('queue', mp4[:-4] + '.txt'); return open(t, encoding='utf-8').read().strip() if os.path.exists(t) else ''

def post_one(mp4):
    path = os.path.join('queue', mp4); size = os.path.getsize(path)
    p = {'media_type': 'REELS', 'upload_type': 'resumable', 'caption': caption_for(mp4), 'share_to_feed': 'true'}
    cover = mp4[:-4] + ' cover.png'
    if COVER_BASE and os.path.exists(os.path.join('covers', cover)): p['cover_url'] = COVER_BASE + urllib.parse.quote(cover)
    track = None
    if USE_IG_AUDIO:
        try:
            track = pick_audio()
            if track: p['audio_configuration'] = json.dumps({'audio_id': track['audio_id'], 'audio_volume': 100, 'video_volume': 1})
        except Exception as e: print('Trending audio unavailable, using the video\'s own music:', str(e)[:300]); track = None
    if track and QUEUE_BASE: p.pop('upload_type', None); p['video_url'] = QUEUE_BASE + urllib.parse.quote(mp4)
    def attempt(p):
        try: c = req('POST', f'{G}/{IGID}/media', p)
        except RuntimeError as e:
            if 'audio_configuration' not in p: raise
            print('Instagram refused the trending track, posting with the video\'s own music:', str(e)[:300]); p.pop('audio_configuration'); c = req('POST', f'{G}/{IGID}/media', p)
        cid = c['id']; uri = c.get('uri') or f'https://rupload.facebook.com/ig-api-upload/{VER}/{cid}'
        if 'video_url' not in p:
          with open(path, 'rb') as f:
            req('POST', uri, data=f.read(), headers={'Authorization': f'OAuth {TOKEN}', 'offset': '0', 'file_size': str(size), 'Content-Type': 'application/octet-stream'})
        for _ in range(60):                                         # wait up to ~10 min for processing
            st = req('GET', f'{G}/{cid}', {'fields': 'status_code,status'})
            if st.get('status_code') == 'FINISHED': return cid
            if st.get('status_code') in ('ERROR', 'EXPIRED'): raise RuntimeError(f'Processing failed for {mp4}: {st}')
            time.sleep(10)
        raise RuntimeError(f'Timed out waiting for {mp4}')
    for k in range(3):                                              # Instagram sometimes fails to fetch the video URL (error 2207052): retry, then upload directly
        try: cid = attempt(p); break
        except RuntimeError as e:
            if 'video_url' not in p or k == 2: raise
            if k == 0: print('Instagram could not fetch the video, retrying in 60 s:', str(e)[:200]); time.sleep(60); continue
            print('Second fetch failed too - uploading the file directly (no trending music this time).'); p.pop('video_url'); p.pop('audio_configuration', None); p['upload_type'] = 'resumable'; track = None
    if 'audio_configuration' not in p: track = None
    pub = req('POST', f'{G}/{IGID}/media_publish', {'creation_id': cid}); mid = pub['id']
    link = req('GET', f'{G}/{mid}', {'fields': 'permalink'}).get('permalink', '')
    row = [datetime.datetime.now(PERTH).strftime('%Y-%m-%d %H:%M'), mp4, link, 'posted'] + ([track['audio_id'], f"{track.get('title', '')} - {track.get('display_artist', '')}"] if track else [])
    with open(LOG, 'a', newline='') as fh: csv.writer(fh).writerow(row)
    print('Posted', mp4, link, '| music:', (track.get('title'), track.get('display_artist')) if track else "the video's own"); return link

def posted(with_dates=False):
    if not os.path.exists(LOG): return {} if with_dates else set()
    rows = [r for r in csv.reader(open(LOG)) if len(r) > 3 and r[3] == 'posted']
    return {r[1]: r[0][:10] for r in rows} if with_dates else {r[1] for r in rows}

def wait_ready(cid, what):
    for _ in range(60):
        st = req('GET', f'{G}/{cid}', {'fields': 'status_code,status'})
        if st.get('status_code') in ('FINISHED', None): return
        if st.get('status_code') in ('ERROR', 'EXPIRED'): raise RuntimeError(f'Processing failed for {what}: {st}')
        time.sleep(5)
    raise RuntimeError(f'Timed out waiting for {what}')

def post_carousel(folder):
    """Instagram carousel from carousels/<folder>/slide*.jpg (JPEG only, 2-10 slides) + caption.txt."""
    assert CAR_BASE, 'Set COVER_BASE_URL (or CAROUSEL_BASE_URL) - Instagram fetches carousel images by public URL'
    d = os.path.join('carousels', folder)
    slides = sorted(f for f in os.listdir(d) if f.lower().startswith('slide') and f.lower().endswith(('.jpg', '.jpeg')))
    if not 2 <= len(slides) <= 10: raise RuntimeError(f'{folder}: need 2-10 JPEG slides, found {len(slides)}')
    cap = os.path.join(d, 'caption.txt'); caption = open(cap, encoding='utf-8').read().strip() if os.path.exists(cap) else ''
    kids = []
    for f in slides:
        url = CAR_BASE + urllib.parse.quote(folder) + '/' + urllib.parse.quote(f)
        c = req('POST', f'{G}/{IGID}/media', {'image_url': url, 'is_carousel_item': 'true'}); wait_ready(c['id'], f); kids.append(c['id'])
    c = req('POST', f'{G}/{IGID}/media', {'media_type': 'CAROUSEL', 'children': ','.join(kids), 'caption': caption}); wait_ready(c['id'], folder)
    mid = req('POST', f'{G}/{IGID}/media_publish', {'creation_id': c['id']})['id']
    link = req('GET', f'{G}/{mid}', {'fields': 'permalink'}).get('permalink', '')
    with open(LOG, 'a', newline='') as fh: csv.writer(fh).writerow([datetime.datetime.now(PERTH).strftime('%Y-%m-%d %H:%M'), 'carousel:' + folder, link, 'posted'])
    print('Posted carousel', folder, link); return link

def post_next_carousel():
    if not os.path.exists('carousels.csv'): print('No carousels.csv - nothing to do.'); return
    done = posted(with_dates=True); today = datetime.datetime.now(PERTH).strftime('%Y-%m-%d')
    blocks = {}
    if os.path.exists('blocks.csv'):
        for r in csv.DictReader(open('blocks.csv')): blocks.setdefault(int(r['block']), []).append(r['queue_file'])
    rows = list(csv.DictReader(open('carousels.csv'))); posted_now = 0
    for r in sorted(rows, key=lambda r: (r.get('post_date') or '9999', int(r.get('after_block') or 0))):
        if 'carousel:' + r['folder'] in done: continue
        if (r.get('post_date') or '').strip():                 # dated carousel: due from 12:30 on that Perth date
            if r['post_date'].strip() > today: print(f"Next carousel '{r['carousel_name']}' is planned for {r['post_date']}."); return
            post_carousel(r['folder']); posted_now += 1; time.sleep(60); continue   # every dated carousel that is due goes out, a minute apart
        if posted_now: return                                   # undated carousels: still one per run
        files = blocks.get(int(r['after_block']), [])
        if not files or any(f not in done for f in files): print(f"Next carousel '{r['carousel_name']}' waits for block {r['after_block']}."); return
        if max(done[f] for f in files) >= today: print(f"Block {r['after_block']} went out today - '{r['carousel_name']}' goes tomorrow at midday."); return
        post_carousel(r['folder']); return
    if not posted_now: print('No carousels waiting.')

GAP_MIN = int(os.environ.get('MIN_GAP_MINUTES', '45'))           # never two reels closer than this

def post_next_reel():
    """Post ONE reel: the next part of the current block. Runs hourly 08:00-15:00 Perth.
    A new block only starts if no block has started today, so one block goes out per day, one reel per hour."""
    now = datetime.datetime.now(PERTH); today = now.strftime('%Y-%m-%d')
    rows = list(csv.DictReader(open('blocks.csv'))); log = {}
    if os.path.exists(LOG):
        for r in csv.reader(open(LOG)):
            if len(r) > 3 and r[3] == 'posted' and not r[1].startswith(('carousel:', '000 ')):
                log[r[1]] = datetime.datetime.strptime(r[0][:16], '%Y-%m-%d %H:%M').replace(tzinfo=PERTH)
    if log and (now - max(log.values())).total_seconds() < GAP_MIN * 60:
        print(f'Last reel went out under {GAP_MIN} min ago - waiting for the next run.'); return
    blocks = {}; block_of = {}
    for r in rows: blocks.setdefault(int(r['block']), []).append(r); block_of[r['queue_file']] = int(r['block'])
    today_posts = sorted((t, f) for f, t in log.items() if t.strftime('%Y-%m-%d') == today and f in block_of)
    today_block = block_of[today_posts[0][1]] if today_posts else None   # the block whose reel went out first today
    for b in sorted(blocks):
        parts = sorted(blocks[b], key=lambda r: int(r['post_order']))
        todo = [r for r in parts if r['queue_file'] not in log]
        if not todo: continue
        if today_block is not None and b != today_block:            # one block per day: only today's block may post today
            print(f"Today's block (block {today_block}) has finished - block {b} goes tomorrow from 08:00."); return
        r = todo[0]
        print(f"Block {b}: {r['block_name']} - posting {r['queue_file']} ({len(todo) - 1} left after this)")
        if not os.path.exists(os.path.join('queue', r['queue_file'])): raise RuntimeError(f"Missing from queue/: {r['queue_file']}")
        post_one(r['queue_file']); return
    print('Nothing left to post. Add more blocks!')

if __name__ == '__main__':
    mode = sys.argv[1] if len(sys.argv) > 1 else 'check'
    if mode == 'check': check()
    elif mode == 'post': check(); post_next_reel()
    elif mode == 'test': check(); post_one(sys.argv[2])
    elif mode == 'audio': check(); audio_report()
    elif mode == 'carousel':
        check()
        if len(sys.argv) > 2 and sys.argv[2].strip(): post_carousel(sys.argv[2].strip())
        else: post_next_carousel()
