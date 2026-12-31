#!/usr/bin/env python3
"""Fetch the owner's published LinkedIn posts using read-only Typefully API requests.
Never save or print API response bodies, private draft titles, scratchpads, or credentials.
"""
import argparse, json, os, re, sys, html
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urlparse, urlencode, urlsplit, urlunsplit
from urllib.request import Request, urlopen, HTTPRedirectHandler, build_opener
from urllib.error import HTTPError, URLError
API='https://api.typefully.com/v2'
PROFILE='/in/neiloconnell'
HOSTS={'linkedin.com','www.linkedin.com'}
class RefuseRedirect(HTTPRedirectHandler):
 def redirect_request(self,*args,**kwargs): raise RuntimeError('Unexpected Typefully API redirect')
OPENER=build_opener(RefuseRedirect())
def get(path, params=None):
 if not path.startswith('/') or '://' in path: raise RuntimeError('Invalid API path')
 key=os.getenv('TYPEFULLY_API_KEY','').strip()
 if key.startswith('Bearer '): key=key[7:].strip()
 if any(ord(ch)<33 or ord(ch)>126 for ch in key): raise RuntimeError('Invalid Typefully credential formatting')
 if not key: raise RuntimeError('TYPEFULLY_API_KEY repository secret is missing')
 req=Request(API+path+('?' + urlencode(params) if params else ''),headers={'Authorization':'Bearer '+key,'Accept':'application/json'},method='GET')
 try:
  with OPENER.open(req,timeout=30) as r: return json.load(r)
 except HTTPError as e: raise RuntimeError(f'Typefully API returned HTTP {e.code}') from None
 except (URLError, ValueError): raise RuntimeError('Typefully API response unavailable or invalid') from None

def pages(path, params=None, max_pages=20):
 for offset in range(0,50*max_pages,50):
  j=get(path,{**(params or {}),'limit':50,'offset':offset})
  if not isinstance(j.get('results'),list): raise RuntimeError('Unexpected Typefully response schema')
  yield from j['results']
  if not j.get('next'): return
 raise RuntimeError('Pagination exceeded safety limit; previous public feed preserved')

def identify_set():
 matches=[]
 for row in pages('/social-sets',max_pages=10):
  sid=int(row['id'])
  detail=get(f'/social-sets/{sid}/')
  li=(detail.get('platforms') or {}).get('linkedin') or {}
  u=urlparse(li.get('profile_url') or '')
  username=(li.get('username') or '').strip('/@').lower()
  if ((u.scheme=='https' and (u.hostname or '').lower() in HOSTS and u.path.rstrip('/').lower()==PROFILE) if li.get('profile_url') else username=='neiloconnell'):
   matches.append(sid)
 if len(matches)!=1: raise RuntimeError('Could not uniquely match Neil’s LinkedIn profile; verify the correct Typefully social set before syncing')
 return matches[0]

def clean_url(value):
 if not isinstance(value,str): return None
 try:
  p=urlsplit(value)
  if p.scheme!='https' or p.hostname not in HOSTS or p.username or p.password or p.port is not None: return None
 except ValueError: return None
 if not (p.path.startswith('/feed/update/urn:li:') or p.path.startswith('/posts/') or p.path.startswith('/pulse/')): return None
 return urlunsplit(('https','www.linkedin.com',p.path.rstrip('/'),'',''))

def published_candidate(d):
 url=clean_url(d.get('linkedin_published_url'))
 if d.get('status')!='published' or not url or not d.get('linkedin_post_published_at'): return None
 try:
  ts=datetime.fromisoformat(d['linkedin_post_published_at'].replace('Z','+00:00'))
  if not ts.tzinfo or ts>datetime.now(timezone.utc): return None
 except (TypeError,ValueError): return None
 return url,ts.astimezone(timezone.utc).isoformat()

def clean_text(t):
 if not isinstance(t,str): return ''
 # Convert Typefully's documented LinkedIn mention notation into public display names.
 t=re.sub(r'@\[([^\]]+)\]\(urn:li:(?:organization|person):[^)]+\)',r'@\1',t)
 # Omit inline comment markers and links, not the visible published LinkedIn body.
 t=re.sub(r'<!--.*?-->','',t,flags=re.S)
 t=re.sub(r'https?://\S+','',t)
 return re.sub(r'\s+',' ',t).strip()

def record(d):
 valid=published_candidate(d)
 if not valid:return None
 platform=(d.get('platforms') or {}).get('linkedin') or {}
 # Require LinkedIn-specific content and not the shared preview or private draft title.
 posts=platform.get('posts') or []
 if not posts:return None
 original=posts[0].get('text') or ''
 full=clean_text(original)
 if not full: return None
 first_line=clean_text(original.strip().splitlines()[0]) or full
 def trim(t,n): return t if len(t)<=n else t[:n].rsplit(' ',1)[0]+'…'
 remainder=full[len(first_line):].strip() if full.startswith(first_line) and len(first_line)<=95 else full
 return {'url':valid[0],'published_at':valid[1],'title':trim(first_line,95),'excerpt':trim(remainder or full,240)}

def live_posts():
 sid=identify_set()
 found={}
 for row in pages(f'/social-sets/{sid}/drafts',{'status':'published','order_by':'-published_at'}):
  if not published_candidate(row):continue
  detail=get(f'/social-sets/{sid}/drafts/{int(row["id"])}')
  if published_candidate(detail)!=published_candidate(row): raise RuntimeError('Publication metadata changed during sync; previous feed preserved')
  item=record(detail)
  if item:found[item['url']]=item
 return sorted(found.values(),key=lambda d:d['published_at'],reverse=True)

def card(d):
 e=html.escape
 date=datetime.fromisoformat(d['published_at']).strftime('%b %d, %Y')
 return f'<article class="publication"><div><p class="post-date">{e(date)} · LinkedIn</p><h3>{e(d["title"])}</h3><p>{e(d["excerpt"])}</p></div><a href="{e(d["url"],quote=True)}" target="_blank" rel="noopener noreferrer">Read on LinkedIn ↗</a></article>'

def render(index,archive,posts):
 s=index.read_text()
 start='<!-- TYPEFULLY_FEED_START -->';end='<!-- TYPEFULLY_FEED_END -->'
 if s.count(start)!=1 or s.count(end)!=1:raise RuntimeError('Publications section markers absent')
 body='\n'.join(card(d) for d in posts[:6])
 if not posts:body='<p class="feed-empty">Recent posts are available on <a href="https://www.linkedin.com/in/neiloconnell/">LinkedIn</a>.</p>'
 if len(posts)>6:body+='<p class="archive-link"><a class="btn" href="publications.html">View the publication archive →</a></p>'
 s=s[:s.index(start)+len(start)]+ '\n'+body+'\n'+s[s.index(end):]
 index.write_text(s)
 style=s.split('<style>',1)[1].split('</style>',1)[0]
 head='<!doctype html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>Publications | Neil OConnell</title><style>'+style+'</style></head>'
 archive.write_text(head+'<body><main class="wrap"><section><div class="section-head"><div><p class="eyebrow">Publications archive</p><h2>Neil OConnell · Perspectives</h2></div><p><a href="index.html#insights">← Return to executive portfolio</a></p></div>'+ '\n'.join(card(d) for d in posts)+'</section></main></body></html>')
def main():
 a=argparse.ArgumentParser()
 a.add_argument('--check',action='store_true')
 a.add_argument('--index',type=Path,default=Path('index.html'))
 a.add_argument('--archive',type=Path,default=Path('publications.html'))
 args=a.parse_args()
 try:
  posts=live_posts()
  if not posts:raise RuntimeError('No matching published LinkedIn posts; inspect permissions and preserve existing website')
  print(f'Verified Neil LinkedIn profile; {len(posts)} eligible published posts. No private material retained.')
  if not args.check: render(args.index,args.archive,posts)
 except Exception as exc:
  if isinstance(exc,RuntimeError):print(str(exc),file=sys.stderr)
  else: print('Unexpected integration error; previous website preserved.',file=sys.stderr)
  sys.exit(1)
if __name__=='__main__':main()
