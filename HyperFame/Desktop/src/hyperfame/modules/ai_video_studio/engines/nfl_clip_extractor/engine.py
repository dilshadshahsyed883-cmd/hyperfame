"""Standalone GPU scan-result consumer; no server or repository changes."""
import argparse
import concurrent.futures as cf
import hashlib
import http.server
import http.client
import contextlib
import json
import os
import re
import shutil
import socket
import subprocess
import sys
import tempfile
import threading
import time
import urllib.request
from pathlib import Path
from urllib.parse import urlparse, urljoin, parse_qs

BLOCK = 512 * 1024
UA = 'Mozilla/5.0'


def load_scan(path):
    p = Path(path)
    if p.stat().st_size > 2 * 1024 * 1024:
        raise ValueError('GPU JSON exceeds 2 MiB')
    d = json.loads(p.read_text(encoding='utf-8-sig'))
    if not isinstance(d, dict) or d.get('state') != 'review':
        raise ValueError('Expected GPU scan-result.json with state=review (no_match has no clips)')
    duration = d.get('duration_ms')
    digest = d.get('source_sha256')
    ranges = d.get('ranges')
    if type(duration) is not int or not 0 < duration <= 86400000:
        raise ValueError('Invalid duration_ms')
    if not isinstance(digest, str) or not re.fullmatch('[a-f0-9]{64}', digest):
        raise ValueError('Invalid source_sha256 (expected 64 lowercase hex characters)')
    if not isinstance(ranges, list) or not 1 <= len(ranges) <= 1000:
        raise ValueError('Expected 1–1000 ranges')
    for r in ranges:
        if not isinstance(r, dict) or type(r.get('start_ms')) is not int or type(r.get('end_ms')) is not int or not 0 <= r['start_ms'] < r['end_ms'] <= duration:
            raise ValueError('Invalid range; use integer milliseconds within source duration')
    return d


def safe_project_name(value):
    """Return a Windows-safe, readable folder name for one extraction project."""
    name = re.sub(r'[<>:\"/\\|?*\x00-\x1f]+', '_', str(value or ''))
    name = re.sub(r'\s+', ' ', name).strip(' ._')
    return (name[:100].rstrip(' .') or 'Project')


def default_project_name(mode, source):
    if mode == 'local':
        return Path(source).stem or 'Project'
    parsed = urlparse(str(source))
    video_id = parse_qs(parsed.query).get('v', [''])[0]
    if not video_id:
        video_id = parsed.path.rstrip('/').rsplit('/', 1)[-1]
    return video_id or 'YouTube Project'


def clip_filename(scene_index, clip_index):
    if type(scene_index) is not int or scene_index < 1 or type(clip_index) is not int or clip_index < 1:
        raise ValueError('Scene and clip numbers must be positive integers')
    return f'S{scene_index}C{clip_index}.mp4'


def next_clip_index(folder, scene_index):
    """Append clips without overwriting files from an earlier run."""
    pattern = re.compile(rf'^S{scene_index}C(\d+)(?:\.partial)?\.mp4$', re.IGNORECASE)
    highest = 0
    for path in Path(folder).iterdir():
        match = pattern.fullmatch(path.name)
        if match:
            highest = max(highest, int(match.group(1)))
    return highest + 1


def next_report_path(folder, scene_index):
    pattern = re.compile(rf'^performance_S{scene_index}_run_(\d+)\.json$', re.IGNORECASE)
    highest = 0
    for path in Path(folder).iterdir():
        match = pattern.fullmatch(path.name)
        if match:
            highest = max(highest, int(match.group(1)))
    return Path(folder) / f'performance_S{scene_index}_run_{highest + 1:03d}.json'


def tool(name):
    data = Path(os.environ.get('LOCALAPPDATA') or Path.home()/'.local'/'share') / 'NFLClipExtractor'
    exe = name + ('.exe' if os.name == 'nt' else '')
    candidate = data / 'tools' / 'ffmpeg' / exe
    return str(candidate) if candidate.is_file() else (shutil.which(name) or name)


class Job:
    def __init__(self, log=print, progress=None):
        self.log = log
        self.progress = progress or (lambda event: None)
        self.cancel = threading.Event()
        self.lock = threading.Lock()
        self.procs = set()
        self.network_lock=threading.Lock(); self.network_bytes=0; self.network_last=0.0; self.network_started=time.monotonic(); self.network_last=self.network_started; self.network_last_bytes=0

    def emit(self, **event):
        self.progress(event)

    def network(self,n):
        with self.network_lock:
            self.network_bytes+=n
            now=time.monotonic()
            if now-self.network_last>=.4:
                rate=(self.network_bytes-self.network_last_bytes)/1e6/max(.001,now-self.network_last); self.network_last=now; self.network_last_bytes=self.network_bytes; self.emit(stage="Network",network_bytes=self.network_bytes,network_mbps=rate)

    def stop(self):
        self.cancel.set()
        with self.lock:
            for p in list(self.procs):
                try: p.kill()
                except OSError: pass

    def check(self):
        if self.cancel.is_set(): raise InterruptedError('Cancelled')

    def command(self, args, timeout=600):
        self.check()
        flags = subprocess.CREATE_NO_WINDOW if os.name == 'nt' else 0
        with self.lock:
            self.check()
            p = subprocess.Popen(args, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, encoding='utf-8', errors='replace', creationflags=flags)
            self.procs.add(p)
        try:
            try:
                if '-progress' in args:
                    # FFmpeg progress on stdout; drain stderr concurrently to avoid pipe deadlocks.
                    errors=[]; clip=Path(args[-1]).name.replace('.partial.mp4','.mp4'); duration=float(args[args.index('-t')+1])
                    def read_progress():
                        for line in p.stdout:
                            if line.startswith('out_time_us='):
                                try: self.emit(stage='Extracting',active_clip=clip,clip_fraction=max(0,min(.99,int(line.split('=',1)[1])/1e6/duration)))
                                except (ValueError,ZeroDivisionError): pass
                    def read_errors():
                        for line in p.stderr:
                            errors.append(line); del errors[:-80]
                    readers=[threading.Thread(target=fn,daemon=True) for fn in (read_progress,read_errors)]
                    for reader in readers: reader.start()
                    try: p.wait(timeout=timeout)
                    finally:
                        if p.poll() is None: p.kill(); p.wait()
                        for reader in readers: reader.join()
                        p.stdout.close(); p.stderr.close()
                    out=''; err=''.join(errors)
                else: out, err = p.communicate(timeout=timeout)
            except subprocess.TimeoutExpired:
                if p.poll() is None: p.kill(); p.communicate()
                raise RuntimeError('Process timed out')
            self.check()
            if p.returncode:
                # Do not expose signed URLs or credentials in logs.
                msg = re.sub(r'https?://[^\s\]\)]+', '[URL]', err[-1800:])
                raise RuntimeError(msg.strip() or f'Process failed ({p.returncode})')
            return out
        finally:
            with self.lock: self.procs.discard(p)


def probe(job, source):
    data = json.loads(job.command([tool('ffprobe'), '-v','error','-show_streams','-show_format','-of','json',str(source)], 90))
    v = next((x for x in data['streams'] if x['codec_type']=='video'), None)
    if v is None: raise ValueError('No video stream')
    duration = float(v.get('duration') or data['format']['duration'])
    return {'duration_ms':round(duration*1000),'video_codec':v.get('codec_name'),'width':v.get('width'),'height':v.get('height'),'audio_codec':next((x.get('codec_name') for x in data['streams'] if x['codec_type']=='audio'),None)}


def sha256(job, path):
    h = hashlib.sha256()
    with open(path,'rb') as f:
        while b := f.read(4*1024*1024):
            job.check(); h.update(b)
    return h.hexdigest()


class RangeStream:
    """Concurrent per-block cache; reusable only for a verified immutable identity."""
    def __init__(self, url, headers, directory, job, block=BLOCK, persistent=None):
        self.url=url; self.headers={k:v for k,v in headers.items() if k.lower() not in ('range','accept-encoding','content-length','host')}
        self.headers.setdefault('User-Agent', UA)
        self.directory=Path(directory); self.directory.mkdir(parents=True,exist_ok=True)
        self.job=job; self.block=block; self.lock=threading.Lock(); self.fetched=0; self.served=0; self.requests=0
        self.cached=set(); self.total=None; self.reserved=0; self.block_locks={}; self.pool=[]; self.validator=None; self.retries=0; self.disk_hits=0; self.disk_hit_bytes=0; self.unique_bytes=0; self.request_seconds=0.0; self.cache_identity="session-only"
        self._fetch_retry(0,0,discover=True)
        self.block=min(self.block,max(4096,self.total//32))
        u=urlparse(url); expiry=parse_qs(u.query).get('expire',['0'])[0]
        signed=u.scheme=='https' and (u.hostname or '').endswith('.googlevideo.com') and expiry.isdigit() and int(expiry)>time.time()
        if persistent and (self.validator or signed):
            identity=[url,sorted(self.headers.items()),self.total,self.validator,self.block]
            self.cache_identity='exact-url'
            # Signed CDN URLs rotate. Bind to the versioned media identity, not token/IP/expiry.
            # Require all identity fields and content samples; otherwise fall back to exact URL.
            q=parse_qs(u.query); fields=[q.get(k,[''])[0] for k in ('id','itag','lmt','clen')]
            if signed and all(fields) and fields[2].isdigit() and fields[3]==str(self.total) and self.total>8192:
                try:
                    head=self._fetch_retry(0,4095); tail=self._fetch_retry(self.total-4096,self.total-1)
                    fingerprint=hashlib.sha256(head+tail).hexdigest()
                    identity=['googlevideo-versioned-v15',fields,sorted(self.headers.items()),self.total,self.validator,self.block,fingerprint]
                    self.cache_identity='versioned-media+edge-samples'
                except (ValueError,OSError,http.client.HTTPException):
                    self.job.check()
            key=hashlib.sha256(json.dumps(identity,sort_keys=True).encode()).hexdigest()
            self.directory=Path(persistent)/key; self.directory.mkdir(parents=True,exist_ok=True); os.utime(self.directory,None)

    @contextlib.contextmanager
    def response(self, headers):
        u=urlparse(self.url); conn=None; reuse=False
        with self.lock:
            if self.pool: conn=self.pool.pop()
        try:
            if conn is None:
                cls=http.client.HTTPSConnection if u.scheme=='https' else http.client.HTTPConnection
                conn=cls(u.hostname,u.port,timeout=18)
            path=u.path or '/'; path+=('?' + u.query) if u.query else ''
            conn.request('GET',path,headers=headers); r=conn.getresponse()
            if 300<=r.status<400:
                conn.close(); conn=None
                with urllib.request.urlopen(urllib.request.Request(self.url,headers=headers),timeout=18) as redirected: yield redirected
            else:
                yield r
                reuse=r.isclosed() and not r.will_close
        finally:
            if conn:
                if reuse:
                    with self.lock:
                        if len(self.pool)<6: self.pool.append(conn); conn=None
                if conn: conn.close()

    def close(self):
        with self.lock:
            for c in self.pool: c.close()
            self.pool.clear()

    def _fetch(self,start,end,discover=False):
        self.job.check(); headers={**self.headers,'Accept-Encoding':'identity','Range':f'bytes={start}-{end}'}
        with self.lock: self.requests+=1
        with self.response(headers) as r:
            m=re.fullmatch(r'bytes (\d+)-(\d+)/(\d+)',r.headers.get('Content-Range',''))
            if r.status in (429,500,502,503,504): raise OSError(f'Transient HTTP {r.status}')
            if r.status!=206 or not m or tuple(map(int,m.groups()[:2]))!=(start,end) or r.headers.get('Content-Encoding','identity').lower()!='identity':
                raise ValueError('Upstream did not honor byte range; full-download fallback disabled')
            total=int(m[3]); etag=r.headers.get('ETag'); etag=etag if etag and not etag.startswith('W/') else None
            with self.lock:
                if self.total is not None and total!=self.total: raise ValueError('Upstream source size changed')
                if self.validator and etag!=self.validator: raise ValueError('Upstream source validator changed')
                self.total=total
                if discover: self.validator=etag
            data=bytearray()
            while len(data)<end-start+1:
                self.job.check()
                try: chunk=r.read(min(65536,end-start+1-len(data)))
                except http.client.IncompleteRead as e:
                    with self.lock: self.fetched+=len(e.partial)
                    self.job.network(len(e.partial))
                    raise OSError('Incomplete byte-range response') from e
                if not chunk: break
                with self.lock: self.fetched+=len(chunk)
                self.job.network(len(chunk)); data.extend(chunk)
            if len(data)!=end-start+1: raise OSError('Incomplete byte-range response')
            return bytes(data)

    def _fetch_retry(self,start,end,discover=False):
        for attempt in range(3):
            began=time.monotonic()
            try: return self._fetch(start,end,discover)
            except (OSError,http.client.HTTPException) as e:
                if attempt==2: raise
                with self.lock: self.retries+=1
                if self.job.cancel.wait(.35*(attempt+1)): self.job.check()
            finally:
                with self.lock: self.request_seconds+=time.monotonic()-began

    def read(self,pos,end):
        idx=pos//self.block; offset=idx*self.block; last=min(offset+self.block,self.total)-1; size=last-offset+1
        with self.lock: lock=self.block_locks.setdefault(idx,threading.Lock())
        with lock:
            self.job.check(); file=self.directory/str(idx)
            if idx not in self.cached:
                with self.lock:
                    if self.unique_bytes+self.reserved+size>=self.total: raise RuntimeError('Partial-only guard: selection would cover the entire stream')
                    self.reserved+=size
                try:
                    if file.is_file() and file.stat().st_size==size:
                        with self.lock: self.disk_hits+=1; self.disk_hit_bytes+=size
                    else:
                        data=self._fetch_retry(offset,last)
                        tmp=file.with_suffix(f'.{os.getpid()}.{threading.get_ident()}.tmp'); tmp.write_bytes(data); os.replace(tmp,file)
                    with self.lock: self.cached.add(idx); self.unique_bytes+=size
                finally:
                    with self.lock: self.reserved-=size
            with file.open('rb') as f:
                f.seek(pos-offset); data=f.read(min(end-pos+1,self.block-(pos-offset),65536))
            with self.lock: self.served+=len(data)
            return data

    def stats(self):
        with self.lock:
            return {'source_bytes':self.total,'upstream_payload_bytes':self.fetched,'relay_bytes_served':self.served,'http_requests':self.requests,'cached_blocks':len(self.cached),'disk_cache_hits':self.disk_hits,'disk_cache_hit_bytes':self.disk_hit_bytes,'request_retries':self.retries,'block_size':self.block,'unique_requested_bytes':self.unique_bytes,'request_seconds_sum':round(self.request_seconds,3),'cache_identity':self.cache_identity}


def cache_size(root):
    root=Path(root)
    return sum(p.stat().st_size for p in root.rglob('*') if p.is_file()) if root.exists() else 0


def prune_cache(root,limit=1024**3,max_age=86400):
    root=Path(root); root.mkdir(parents=True,exist_ok=True)
    entries=sorted((p for p in root.iterdir() if p.is_dir()),key=lambda p:p.stat().st_mtime)
    total=cache_size(root)
    for p in entries:
        if total<=limit and time.time()-p.stat().st_mtime<=max_age: continue
        size=cache_size(p); shutil.rmtree(p); total-=size
    return total


class Relay:
    def __init__(self, streams):
        self.streams=streams; self.errors=[]
        outer=self
        class Handler(http.server.BaseHTTPRequestHandler):
            protocol_version='HTTP/1.1'
            def log_message(self,*args): pass
            def do_HEAD(self): self.handle_range(False)
            def do_GET(self): self.handle_range(True)
            def handle_range(self, body):
                try: s=outer.streams[int(self.path.strip('/'))]
                except (IndexError,ValueError): self.send_error(404); return
                start,end=0,s.total-1; raw=self.headers.get('Range')
                if raw:
                    m=re.fullmatch(r'bytes=(\d+)-(\d*)',raw)
                    if not m: self.send_error(416); return
                    start=int(m[1]); end=min(end,int(m[2])) if m[2] else end
                if not 0<=start<=end<s.total: self.send_error(416); return
                self.send_response(206 if raw else 200)
                if raw: self.send_header('Content-Range',f'bytes {start}-{end}/{s.total}')
                self.send_header('Content-Length',str(end-start+1)); self.send_header('Accept-Ranges','bytes'); self.send_header('Connection','close'); self.end_headers()
                self.close_connection=True
                if not body: return
                try:
                    self.connection.settimeout(45)
                    self.connection.setsockopt(socket.SOL_SOCKET,socket.SO_SNDBUF,65536)
                    pos=start
                    while pos<=end:
                        data=s.read(pos,end)
                        if not data: raise RuntimeError('Empty cache block')
                        self.wfile.write(data); pos+=len(data)
                except (BrokenPipeError,ConnectionResetError,ConnectionAbortedError): pass
                except Exception as e:
                    outer.errors.append(re.sub(r'https?://[^\s]+','[URL]',str(e)))
        self.server=http.server.ThreadingHTTPServer(('127.0.0.1',0),Handler)
        self.server.daemon_threads=False
        self.thread=threading.Thread(target=self.server.serve_forever,daemon=True)
    def __enter__(self): self.thread.start(); return self
    def url(self,i): return f'http://127.0.0.1:{self.server.server_port}/{i}'
    def __exit__(self,*args): self.server.shutdown(); self.server.server_close(); self.thread.join()


def stream_kind(f):
    protocol=f.get('protocol')
    if protocol in ('http','https') and f.get('url') and not f.get('fragments'):
        return 'direct'
    if protocol in ('m3u8','m3u8_native') and f.get('url'):
        return 'hls'
    if protocol in ('http_dash_segments','dash') and f.get('fragments'):
        return 'dash'
    return None


def format_summary(f):
    return {k:f.get(k) for k in ('format_id','protocol','ext','width','height','vcodec','acodec')} | {'kind':stream_kind(f)}


def candidate_formats(d,max_height=1080):
    # yt-dlp's formats are ordered worst to best. Do not rely on its selected pair.
    fs=[f for f in reversed(d.get('formats') or d.get('requested_formats') or [d]) if isinstance(f,dict) and not f.get('has_drm') and stream_kind(f)]
    video=[f for f in fs if f.get('vcodec') not in (None,'none') and f.get('ext')=='mp4' and isinstance(f.get('height'),(int,float)) and 0<f['height']<=max_height]
    audio=[f for f in fs if f.get('vcodec')=='none' and f.get('acodec') not in (None,'none') and f.get('ext') in ('m4a','mp4')]
    # Prefer direct pairs; retain segmented alternatives and mixed pairs.
    pairs=[]
    # Keep audio alternatives from each supported transport.
    audio=[f for kind in ('direct','hls','dash') for f in [x for x in audio if stream_kind(x)==kind][:4]]
    for v in video:
        if v.get('acodec') not in (None,'none'): pairs.append([v])
        else:
            pairs.extend([v,a] for a in audio[:12])
    pairs.sort(key=lambda pair: (sum(stream_kind(f)!='direct' for f in pair), -(pair[0].get('height') or 0), not str(pair[0].get('vcodec','')).startswith(('avc1','h264')), -(pair[0].get('tbr') or 0), -(pair[-1].get('abr') or 0)))
    # Reserve candidates for each transport combination; avoid exhausting attempts on one type.
    counts={}; result=[]; deferred=[]; seen=set()
    # Try distinct video formats before trying alternate audio for the same video.
    for pair in pairs:
        k=(pair[0].get('format_id'),pair[0].get('url'))
        if k in seen: deferred.append(pair)
        else: seen.add(k); result.append(pair)
    pairs=sorted(result+deferred,key=lambda pair:sum(stream_kind(f)!='direct' for f in pair)); result=[]
    for pair in pairs:
        key=tuple(stream_kind(f) for f in pair)
        if counts.get(key,0)>=4: continue
        counts[key]=counts.get(key,0)+1; result.append(pair)
    return result


def youtube_metadata(job,url):
    u=urlparse(url)
    if u.scheme not in ('https','http') or u.hostname not in ('youtube.com','www.youtube.com','m.youtube.com','youtu.be','music.youtube.com'):
        raise ValueError('Enter a YouTube video URL')
    args=[sys.executable,'-m','yt_dlp','--no-playlist','--skip-download','--dump-single-json','--no-warnings','-f','bv[ext=mp4]+ba[ext=m4a]/b[ext=mp4]/best',url]
    d=json.loads(job.command(args,120))
    if d.get('is_live') or not d.get('duration'): raise ValueError('Live/unknown-duration videos unsupported')
    candidates=candidate_formats(d,4320)
    if not candidates: raise ValueError('No supported MP4 video/audio streams (direct HTTP, VOD HLS, or explicit DASH fragments)')
    return d,candidates[0]


class SegmentStream:
    """VOD media segments cached once. No live, encrypted, discontinuous or implicit DASH manifests."""
    def __init__(self,f,headers,directory,job):
        self.kind=stream_kind(f); self.directory=Path(directory); self.directory.mkdir(); self.job=job
        self.headers={k:v for k,v in headers.items() if k.lower() not in ('range','accept-encoding','content-length','host')}; self.headers.setdefault('User-Agent',UA)
        self.lock=threading.Lock(); self.fetched=0; self.requests=0; self.cache={}; self.selected=set(); self.parts=[]; self.init=None
        if self.kind=='hls': self.parse_hls(f['url'])
        else: self.parse_dash(f)
        if len(self.parts)<2: raise ValueError('Segmented stream requires at least two timed media fragments')
    def fetch(self,url,limit,byte_range=None,media=True):
        self.job.check(); headers={**self.headers,'Accept-Encoding':'identity'}
        if urlparse(url).scheme not in ('http','https'): raise ValueError('Unsupported segment URL scheme')
        if byte_range: headers['Range']=f'bytes={byte_range[0]}-{byte_range[1]}'
        with urllib.request.urlopen(urllib.request.Request(url,headers=headers),timeout=30) as r:
            self.requests+=1
            if byte_range:
                m=re.fullmatch(r'bytes (\d+)-(\d+)/(\d+)',r.headers.get('Content-Range',''))
                if r.status!=206 or not m or tuple(map(int,m.groups()[:2]))!=byte_range: raise ValueError('Segment byte range not honored')
            elif r.status!=200: raise ValueError('Unexpected segment response')
            if r.headers.get('Content-Encoding','identity').lower()!='identity': raise ValueError('Unexpected segment content encoding')
            data=bytearray()
            while True:
                self.job.check(); chunk=r.read(min(65536,limit+1-len(data)))
                if not chunk: break
                data.extend(chunk)
                if media: self.fetched+=len(chunk); self.job.network(len(chunk))
                if len(data)>limit: raise ValueError('Segment exceeds safety size limit')
            if byte_range and len(data)!=byte_range[1]-byte_range[0]+1: raise ValueError('Incomplete segment byte range')
            if not data: raise ValueError('Empty segment')
            return bytes(data)
    def parse_hls(self,url):
        raw=self.fetch(url,2*1024*1024,media=False).decode('utf-8-sig')
        lines=[x.strip() for x in raw.splitlines() if x.strip()]
        if not lines or lines[0]!='#EXTM3U' or '#EXT-X-ENDLIST' not in lines: raise ValueError('Only finite HLS media playlists supported')
        if any(x.startswith(('#EXT-X-STREAM-INF','#EXT-X-DISCONTINUITY','#EXT-X-GAP','#EXT-X-PART:','#EXT-X-I-FRAMES-ONLY')) for x in lines): raise ValueError('HLS master/discontinuous/low-latency playlist unsupported')
        duration=None; start=0.; pending=None; previous_end=0; previous_url=None
        for line in lines:
            if line.startswith('#EXT-X-KEY:') and not re.search(r'(?:^|,)METHOD=NONE(?:,|$)',line.split(':',1)[1]): raise ValueError('Encrypted HLS unsupported')
            if line.startswith('#EXT-X-MAP:'):
                m=re.search(r'URI="([^"]+)"',line); br=re.search(r'BYTERANGE="(\d+)@(\d+)"',line)
                if not m: raise ValueError('Invalid HLS init map')
                if 'BYTERANGE=' in line and not br: raise ValueError('Unsupported HLS init byte range')
                init=(urljoin(url,m[1]),(int(br[2]),int(br[2])+int(br[1])-1) if br else None)
                if self.init and self.init!=init: raise ValueError('Changing HLS init map unsupported')
                self.init=init
            elif line.startswith('#EXTINF:'): duration=float(line.split(':',1)[1].split(',',1)[0])
            elif line.startswith('#EXT-X-BYTERANGE:'):
                m=re.fullmatch(r'(\d+)(?:@(\d+))?',line.split(':',1)[1]);
                if not m: raise ValueError('Invalid HLS byte range')
                pending=(int(m[1]),int(m[2]) if m[2] is not None else None)
            elif not line.startswith('#'):
                if duration is None or not 0<duration<=3600: raise ValueError('Invalid HLS segment duration')
                uri=urljoin(url,line); br=None
                if pending:
                    n,offset=pending
                    if offset is None and previous_url!=uri: raise ValueError('Invalid implicit HLS byte range')
                    offset=previous_end if offset is None else offset; br=(offset,offset+n-1); previous_end=offset+n
                previous_url=uri if br else None; self.parts.append((start,duration,uri,br)); start+=duration; duration=None; pending=None
    def parse_dash(self,f):
        start=0.; base=f.get('fragment_base_url') or f.get('url') or ''
        for fragment in f['fragments']:
            uri=urljoin(base,fragment.get('url') or fragment.get('path') or '')
            if not uri or uri==base and not fragment.get('url'): raise ValueError('DASH fragment URL missing')
            duration=fragment.get('duration'); br=None
            if fragment.get('range'):
                raw=fragment['range']; m=re.fullmatch(r'(\d+)-(\d+)',str(raw))
                if not m: raise ValueError('Unsupported DASH byte range')
                br=tuple(map(int,m.groups()))
            if duration is None:
                if self.init or self.parts: raise ValueError('DASH fragments lack explicit timing')
                self.init=(uri,br); continue
            if not isinstance(duration,(int,float)) or not 0<duration<=3600: raise ValueError('Invalid DASH segment duration')
            self.parts.append((start,float(duration),uri,br)); start+=duration
        if not self.init: raise ValueError('DASH initialization fragment missing')
    def cached(self,uri,br,extension):
        key=(uri,br)
        if key not in self.cache:
            path=self.directory/(f'part_{len(self.cache):06d}'+extension)
            limit=128*1024*1024 if br is None else min(128*1024*1024,br[1]-br[0]+1)
            path.write_bytes(self.fetch(uri,limit,br)); self.cache[key]=path
        return self.cache[key]
    def prepare(self,a,b,index):
        # Select only segments intersecting the requested interval.
        ids=[i for i,(start,duration,_,_) in enumerate(self.parts) if start<b and start+duration>a]
        if not ids: raise ValueError('Requested time not covered by media playlist')
        if self.parts[ids[-1]][0]+self.parts[ids[-1]][1]+.12<b: raise ValueError('Requested end not covered by media playlist')
        # Segment boundary typically starts on a keyframe; avoid downloading unnecessary preceding segment.
        with self.lock:
            self.job.check()
            if len(self.selected.union(ids))>=len(self.parts): raise ValueError('Partial-only guard: selection would fetch every media segment')
            self.selected.update(ids)
            init=self.cached(*self.init,'.mp4') if self.init else None
            paths=[self.cached(self.parts[i][2],self.parts[i][3],'.m4s' if init else '.ts') for i in ids]
            if init:
                # The fMP4 demuxer uses the first fragment decode timestamp as input start.
                target=self.directory/f'clip_{index:04d}.mp4'
                with target.open('wb') as out:
                    for path in [init,*paths]:
                        with path.open('rb') as src: shutil.copyfileobj(src,out)
                return str(target),max(0,a-self.parts[ids[0]][0])
            # MPEG-TS segments use a finite local HLS playlist.
            import math
            lines=['#EXTM3U','#EXT-X-VERSION:7',f'#EXT-X-TARGETDURATION:{math.ceil(max(self.parts[i][1] for i in ids))}', '#EXT-X-MEDIA-SEQUENCE:0','#EXT-X-PLAYLIST-TYPE:VOD']
            if init: lines.append(f'#EXT-X-MAP:URI="{init.name}"')
            for i,path in zip(ids,paths): lines.extend([f'#EXTINF:{self.parts[i][1]:.9f},',path.name])
            lines.append('#EXT-X-ENDLIST'); target=self.directory/f'clip_{index:04d}.m3u8'; target.write_text('\n'.join(lines)+'\n',encoding='utf-8')
            return str(target),max(0,a-self.parts[ids[0]][0])
    def stats(self):
        return {'kind':self.kind,'source_bytes':None,'upstream_payload_bytes':self.fetched,'http_requests':self.requests,'total_media_segments':len(self.parts),'selected_media_segments':len(self.selected),'cached_objects':len(self.cache)}


def encoder_args(encoder,threads):
    if encoder=='h264_nvenc': return ['-c:v',encoder,'-preset','p4','-rc','vbr','-cq','19','-b:v','0','-threads',str(threads),'-pix_fmt','yuv420p','-c:a','aac','-b:a','192k']
    return ['-c:v','libx264','-preset','veryfast','-crf','18','-threads',str(threads),'-pix_fmt','yuv420p','-c:a','aac','-b:a','192k']


def select_encoder(job, preference):
    if preference=='cpu': return 'libx264','CPU selected'
    try:
        job.command([tool('ffmpeg'),'-nostdin','-v','error','-f','lavfi','-i','color=c=black:s=128x128:r=25:d=0.12','-frames:v','2',*encoder_args('h264_nvenc',1),'-an','-f','null','-'],20)
        return 'h264_nvenc','NVENC test encode passed'
    except Exception as e:
        job.check(); return 'libx264','NVENC test unavailable; CPU fallback: '+(str(e).splitlines()[0][:240] if str(e) else 'NVENC unavailable')


def extract(job, source, scan_file, output, mode='local', parallel=3, allow_mismatch=False, block_size=BLOCK, cache_dir=None, retries=2, cut_mode='fast', include_audio=True, max_height=1080, encoder_preference='auto', project_name=None, scene_index=1):
    if max_height not in (480,720,1080,1440,2160): raise ValueError('Invalid resolution cap')
    if encoder_preference not in ('auto','cpu'): raise ValueError('Invalid encoder preference')
    if cut_mode not in ('fast','accurate','smart'): raise ValueError('Invalid cut mode')
    started=time.monotonic(); scan=load_scan(scan_file); job.check()
    batch_duration=scan.get('duration_source')=='batch_ranges'
    if batch_duration and mode!='youtube': raise ValueError('Batch ranges require a YouTube source')
    out=Path(output); out.mkdir(parents=True,exist_ok=True)
    if type(scene_index) is not int or scene_index < 1:
        raise ValueError('scene_index must be a positive integer')
    project=safe_project_name(project_name or default_project_name(mode,source))
    # The selected output folder is the project folder when its name already matches;
    # otherwise create/reuse one named folder beneath the selected output root.
    folder=out if out.name.casefold()==project.casefold() else out/project
    folder.mkdir(parents=True,exist_ok=True)
    first_clip_index=next_clip_index(folder,scene_index)
    report={'mode':mode,'project':project,'scene_index':scene_index,'requested_ranges':len(scan['ranges']),'source_sha256':scan['source_sha256'],'expected_duration_ms':scan['duration_ms'],'parallel':parallel,'clips':[],'status':'failed','source_hash_verified':False,'warnings':[]}
    job.log(f'Project output: {folder}'); job.emit(stage='Preparing',done=0,total=len(scan['ranges']))
    report.update(block_size=block_size,clip_retries=retries,persistent_cache_enabled=bool(cache_dir),cut_mode=cut_mode,include_audio=bool(include_audio),youtube_max_height=max_height,encoder_preference=encoder_preference)
    threads=max(1,min(4,(os.cpu_count() or 4)//max(1,min(6,int(parallel)))))
    report['ffmpeg_threads_per_clip']=threads
    relay=None; streams=[]; temp=None; input_specs=[]
    try:
        if cache_dir: prune_cache(cache_dir)
        if mode=='local':
            src=Path(source).resolve(strict=True); info=probe(job,src)
            job.log('Verifying local source SHA256...')
            digest=sha256(job,src); report['source_hash_verified']=digest==scan['source_sha256']; report['actual_source_sha256']=digest
            if not report['source_hash_verified'] and not allow_mismatch: raise ValueError('Local source SHA256 does not match GPU JSON. Select the original source or explicitly allow mismatch.')
            inputs=[str(src)]; report['source_bytes']=src.stat().st_size
            # Smart copy is allowed only when both boundaries are known local keyframes.
            keys=set()
            if cut_mode=='smart':
                try:
                    raw=job.command([tool('ffprobe'),'-v','error','-select_streams','v:0','-skip_frame','nokey','-show_frames','-show_entries','frame=best_effort_timestamp_time','-of','json',str(src)],120)
                    keys={round(float(f['best_effort_timestamp_time'])*1000) for f in json.loads(raw).get('frames',[]) if 'best_effort_timestamp_time' in f}
                except Exception as e:
                    job.check(); report['warnings'].append('Smart keyframe check unavailable; using accurate encoding')
        else:
            job.log('Resolving YouTube metadata once...')
            meta_started=time.monotonic(); d,formats=youtube_metadata(job,source); report['metadata_seconds']=round(time.monotonic()-meta_started,3)
            temp=tempfile.TemporaryDirectory(prefix='segment_cache_')
            candidates=candidate_formats(d,max_height)
            # Preserve test fixtures and metadata without formats, but honor resolution cap.
            if not d.get('formats') and not d.get('requested_formats'): candidates=[formats] if (formats[0].get('height') or 0)<=max_height else []
            if not candidates: raise ValueError(f'No compatible MP4 stream at or below {max_height}p; choose a higher cap explicitly')
            if not include_audio:
                # Discard separate audio inputs before opening any media connections.
                video_candidates=[]; seen=set()
                for pair in candidates:
                    v=pair[0]; key=(v.get('format_id'),v.get('url'))
                    if key not in seen: video_candidates.append([v]); seen.add(key)
                candidates=video_candidates
            report['stream_selection_attempts']=[]
            for attempt,pair in enumerate(candidates):
                job.check(); trial=[]; specs=[]; direct=[]
                summary=[format_summary(f) for f in pair]
                job.log('Trying streams: '+str(summary))
                try:
                    for i,f in enumerate(pair):
                        headers={**d.get('http_headers',{}),**f.get('http_headers',{})}; path=Path(temp.name)/f'{attempt}_{i}'
                        kind=stream_kind(f) or ('direct' if f.get('url') and not f.get('protocol') else None)
                        if kind=='direct':
                            obj=RangeStream(f['url'],headers,path,job,block=min(block_size,128*1024) if f.get('vcodec')=='none' else block_size,persistent=cache_dir); specs.append(('direct',len(direct))); direct.append(obj)
                        elif kind in ('hls','dash'):
                            obj=SegmentStream(f,headers,path,job); specs.append(('segment',obj))
                        else: raise ValueError('Unsupported stream protocol')
                        trial.append(obj)
                    if direct: relay=Relay(direct); relay.__enter__()
                    streams=trial; input_specs=specs; formats=pair
                    report['stream_selection_attempts'].append({'formats':summary,'status':'selected'}); break
                except Exception as e:
                    error=re.sub(r'https?://[^\s]+','[URL]',str(e)); report['stream_selection_attempts'].append({'formats':summary,'status':'rejected','error':error,'known_payload_bytes':sum(x.fetched for x in trial)})
                    job.log('Stream rejected: '+error)
                    if relay: relay.__exit__(None,None,None); relay=None
                    for obj in trial:
                        if isinstance(obj,RangeStream): obj.close()
            else: raise ValueError('No compatible partial-download stream; see stream_selection_attempts')
            report['selected_formats']=[format_summary(f) for f in formats]
            info={'duration_ms':round(d['duration']*1000),'video_codec':formats[0].get('vcodec'),'width':formats[0].get('width'),'height':formats[0].get('height'),'audio_codec':formats[-1].get('acodec')}
            report['source_hash_note']='Not verified: full YouTube download deliberately avoided; stream may differ from GPU source.'
        report['source_info']=info
        if batch_duration:
            # Imported timestamps are not a claim about the full source duration.
            report['expected_duration_ms']=None
            report['duration_source']='youtube_metadata'
        delta=info['duration_ms']-scan['duration_ms'] if not batch_duration else 0
        report['duration_delta_ms']=delta
        if abs(delta)>2000:
            warning=f"Source duration differs from GPU JSON: actual {info['duration_ms']} ms, expected {scan['duration_ms']} ms. Continuing with valid ranges; source alignment is not guaranteed."
            report['warnings'].append(warning); job.log('WARNING: '+warning)
        encoder='libx264'
        if cut_mode!='fast':
            enc_started=time.monotonic(); encoder,reason=select_encoder(job,encoder_preference); report.update(encoder=encoder,encoder_note=reason,encoder_probe_seconds=round(time.monotonic()-enc_started,3)); job.log(reason)
        job.emit(stage="Extracting",done=0,total=len(scan['ranges']))
        def cut(item):
            i,r=item; a,b=r['start_ms'],r['end_ms']; t=time.monotonic()
            clip_index=first_clip_index+i-1
            name=clip_filename(scene_index,clip_index); target=folder/name; partial=folder/(Path(name).stem+'.partial.mp4'); result={'name':name,'label':r.get('name',''),'scene_index':scene_index,'clip_index':clip_index,'start_ms':a,'end_ms':b,'requested_duration_ms':b-a,'origin':r.get('origin'),'status':'failed'}
            if b>info['duration_ms']:
                result.update(status='skipped',error='Clip extends beyond actual source duration',seconds=0.0)
                job.log(f'{name}: skipped — {result["error"]}'); return result
            result['attempt_errors']=[]
            selected='copy' if cut_mode=='fast' or (cut_mode=='smart' and mode=='local' and a in keys and (b in keys or b==info['duration_ms'])) else 'accurate'
            result['cut_strategy']=selected
            active_encoder=encoder; result.update(prepare_seconds=0.0,ffmpeg_seconds=0.0,probe_seconds=0.0)
            if cut_mode=='smart': result['smart_reason']='Both local boundaries are keyframes' if selected=='copy' else 'Boundary alignment not verified; accurate encoding'
            for attempt in range(1,max(0,min(3,retries))+2):
                if job.cancel.is_set(): break
                result['attempts']=attempt
                try:
                    job.emit(stage='Extracting',active_clip=name,clip_fraction=0.0)
                    prep_started=time.monotonic()
                    args=[tool('ffmpeg'),'-nostdin','-hide_banner','-loglevel','error','-n','-filter_threads','1','-progress','pipe:1','-nostats']
                    cut_inputs=[(inp,a/1000,False) for inp in inputs] if mode=='local' else []
                    if mode=='youtube':
                        for kind,obj in input_specs:
                            if kind=='direct': cut_inputs.append((relay.url(obj),a/1000,False))
                            else:
                                path,offset=obj.prepare(a/1000,b/1000,i); cut_inputs.append((path,offset,path.endswith('.m3u8')))
                    # On a short accurate remote result, retry with earlier seek and output trim.
                    # Do not pad frames or pretend a short output is exact.
                    preroll=min(a/1000,2.0 if attempt==2 else 8.0) if selected=='accurate' and mode=='youtube' and attempt>1 and all(k=='direct' for k,_ in input_specs) else 0.0
                    result['preroll_seconds']=preroll
                    for inp,offset,segmented in cut_inputs:
                        if segmented: args+=['-protocol_whitelist','file','-allowed_extensions','ALL']
                        if selected=='accurate': args+=['-threads',str(threads)]
                        args+=['-ss',f'{max(0,offset-preroll):.3f}','-i',inp]
                    if preroll: args+=['-ss',f'{preroll:.3f}']
                    args+=['-map','0:v:0']
                    if include_audio: args+=['-map',('1:a:0?' if len(cut_inputs)>1 else '0:a:0?')]
                    else: args+=['-an']
                    args+=['-t',f'{(b-a)/1000:.3f}']
                    if selected=='copy': args+=['-c','copy','-avoid_negative_ts','make_zero']
                    else: args+=encoder_args(active_encoder,threads)
                    args+=['-movflags','+faststart',str(partial)]
                    result['prepare_seconds']+=time.monotonic()-prep_started
                    def run_encode(command):
                        began=time.monotonic()
                        try: job.command(command,600)
                        finally: result['ffmpeg_seconds']+=time.monotonic()-began
                    def run_probe():
                        began=time.monotonic()
                        try: return probe(job,partial)
                        finally: result['probe_seconds']+=time.monotonic()-began
                    try: run_encode(args)
                    except Exception as exc:
                        job.check()
                        if selected!='accurate' or active_encoder!='h264_nvenc': raise
                        result['attempt_errors'].append('NVENC runtime fallback: '+str(exc)); partial.unlink(missing_ok=True)
                        idx=args.index('-c:v'); end=args.index('-movflags'); active_encoder='libx264'; args[idx:end]=encoder_args(active_encoder,threads); run_encode(args)
                    actual=run_probe()
                    if include_audio and info.get('audio_codec') not in (None,'none') and not actual['audio_codec']: raise RuntimeError('Missing expected audio')
                    if selected=='accurate' and abs(actual['duration_ms']-(b-a))>120: raise RuntimeError(f"Accurate duration deviation: {actual['duration_ms']} ms vs {b-a} ms")
                    if selected=='copy' and cut_mode=='smart' and abs(actual['duration_ms']-(b-a))>120:
                        partial.unlink(missing_ok=True); selected='accurate'; result['cut_strategy']=selected; result['smart_reason']='Copy duration deviation; accurate fallback'
                        # Run fallback immediately, even when user has disabled retries.
                        idx=args.index('-c'); args[idx:idx+4]=encoder_args('libx264',threads); active_encoder='libx264'; run_encode(args); actual=run_probe()
                        if abs(actual['duration_ms']-(b-a))>120 or (include_audio and info.get('audio_codec') not in (None,'none') and not actual['audio_codec']): raise RuntimeError('Accurate fallback validation failed')
                    if actual['duration_ms']<max(1,b-a-120): raise RuntimeError(f"Output too short: {actual['duration_ms']} ms vs {b-a} ms")
                    job.check(); partial.rename(target)
                    result.update(status='completed',encoder=active_encoder if selected=='accurate' else 'copy',size_bytes=target.stat().st_size,actual=actual,duration_delta_ms=actual['duration_ms']-(b-a),timestamp_accuracy='Keyframe-dependent; exact source frame offset not measured' if selected=='copy' else 'Accurate seek with re-encoding; output duration verified, exact source frame offset not measured')
                    result.pop('error',None)
                    if selected=='copy' and abs(result['duration_delta_ms'])>500: result['duration_warning']='Stream copy duration differs by more than 500 ms'
                    break
                except Exception as e:
                    result['error']=str(e); partial.unlink(missing_ok=True)
                    result['attempt_errors'].append(str(e))
                if attempt<=retries and not job.cancel.is_set():
                    job.log(f'{name}: retry {attempt}/{retries} — {result.get("error","failed")}'); job.cancel.wait(.5*attempt)
            if job.cancel.is_set() and result['status']!='completed': result.update(status='cancelled',error='Cancelled')
            for key in ('prepare_seconds','ffmpeg_seconds','probe_seconds'): result[key]=round(result[key],3)
            result['seconds']=round(time.monotonic()-t,3); job.log(f'{name}: {result["status"]} ({result["seconds"]}s)'+(' — '+result['error'] if 'error' in result else '')); return result
        with cf.ThreadPoolExecutor(max_workers=max(1,min(6,int(parallel)))) as pool:
            pending=[pool.submit(cut,item) for item in enumerate(scan['ranges'],1)]
            for future in cf.as_completed(pending):
                result=future.result(); report['clips'].append(result)
                stats=[x.stats() for x in streams]; job.emit(stage='Extracting',done=len(report['clips']),total=len(scan['ranges']),completed=sum(c['status']=='completed' for c in report['clips']),failed=sum(c['status']=='failed' for c in report['clips']),downloaded=sum(x['upstream_payload_bytes'] for x in stats),cache_hits=sum(x.get('disk_cache_hits',0) for x in stats),clip=result['name'],clip_status=result['status'])
        report['clips'].sort(key=lambda c:(c.get('scene_index',scene_index),c.get('clip_index',0)))
        n=sum(c['status']=='completed' for c in report['clips']); report['completed']=n; report['skipped']=sum(c['status']=='skipped' for c in report['clips'])
        report['status']='cancelled' if job.cancel.is_set() else 'completed' if n==len(scan['ranges']) else 'partial' if n else 'failed'
    except Exception as e:
        report['status']='cancelled' if job.cancel.is_set() else 'failed'; report['error']=str(e); job.log(str(e))
    finally:
        if relay:
            relay.__exit__(None,None,None); report['relay_errors']=relay.errors[:20]
        if streams:
            report['streams']=[s.stats() for s in streams]; fetched=sum(s.fetched for s in streams)
            report['upstream_payload_bytes']=fetched
            hits=sum(x.get('disk_cache_hits',0) for x in report['streams']); blocks=sum(x.get('cached_blocks',0) for x in report['streams']); saved=sum(x.get('disk_cache_hit_bytes',0) for x in report['streams'])
            report.update(disk_cache_hits=hits,disk_cache_hit_bytes=saved,disk_cache_hit_percent=round(100*hits/blocks,2) if blocks else None)
            if all(isinstance(s,RangeStream) for s in streams):
                total=sum(s.total for s in streams); report.update(source_bytes=total,estimated_payload_saving_percent=round(100*(1-fetched/total),2))
            else:
                report.update(source_bytes=None,estimated_payload_saving_percent=None)
            report['network_measurement']='Selected streams: HTTP media response body bytes read; excludes metadata/manifests, failed candidate probes, TLS/HTTP overhead, retransmissions and buffered unread bytes. Segmented source size unknown.'

        for stream in streams:
            if isinstance(stream,RangeStream): stream.close()
        if temp: temp.cleanup()
        if cache_dir:
            try: report['persistent_cache_bytes']=prune_cache(cache_dir)
            except OSError as e: report['warnings'].append('Cache cleanup failed: '+str(e))
        report['timing_note']='FFmpeg time includes overlapping origin fetch, decode, encode and mux; sums across concurrent clips/requests are not wall time. Separate decode/encode times are not measured.'; report['timing_sums']={k:round(sum(c.get(k,0) for c in report['clips']),3) for k in ('prepare_seconds','ffmpeg_seconds','probe_seconds')}; report['wall_seconds']=round(time.monotonic()-started,3); report['output_bytes']=sum(c.get('size_bytes',0) for c in report['clips']); report_path=next_report_path(folder,scene_index); report_path.write_text(json.dumps(report,indent=2),encoding='utf-8'); job.log(f'Report: {report_path}')
    return report,folder


if __name__=='__main__':
    p=argparse.ArgumentParser(); p.add_argument('--mode',choices=['local','youtube'],required=True); p.add_argument('--source',required=True); p.add_argument('--json',required=True); p.add_argument('--output',required=True); p.add_argument('--parallel',type=int,choices=range(1,7),default=3); p.add_argument('--allow-mismatch',action='store_true'); p.add_argument('--cut-mode',choices=['fast','accurate','smart'],default='fast'); p.add_argument('--no-audio',action='store_true'); p.add_argument('--max-height',type=int,choices=(480,720,1080,1440,2160),default=1080); p.add_argument('--encoder',choices=('auto','cpu'),default='auto'); a=p.parse_args(); r,_=extract(Job(),a.source,a.json,a.output,a.mode,a.parallel,a.allow_mismatch,cut_mode=a.cut_mode,include_audio=not a.no_audio,max_height=a.max_height,encoder_preference=a.encoder); sys.exit(0 if r['status']=='completed' else 1)
