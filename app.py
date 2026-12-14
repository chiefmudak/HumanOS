import html, hashlib, hmac, sqlite3, secrets, json, os, time
from http.server import ThreadingHTTPServer, BaseHTTPRequestHandler
from http.cookies import SimpleCookie
from pathlib import Path
from urllib.parse import urlsplit
DB=os.getenv('DB','humanos.db')
URL=os.getenv('DATABASE_URL')
class PG:
 def __enter__(self):
  import psycopg
  from psycopg.rows import dict_row
  self.c=psycopg.connect(URL); return self
 def __exit__(self,*args): return self.c.__exit__(*args)
 def execute(self,q,args=()):
  if q=='BEGIN IMMEDIATE': q='SELECT pg_advisory_xact_lock(928471)'
  if 'INSERT OR IGNORE' in q: q=q.replace('INSERT OR IGNORE','INSERT')+' ON CONFLICT DO NOTHING'
  return self.c.execute(q.replace('?','%s'),args)
 def executescript(self,q):
  for x in q.split(';'):
   if x.strip(): self.execute(x)
class Row(dict):
 def __getitem__(self,k): return list(self.values())[k] if isinstance(k,int) else super().__getitem__(k)

# PostgreSQL rows support both positional and named access.
def db():
 if URL:
  class Conn(PG):
   def __enter__(self):
    super().__enter__()
    self.c.row_factory=lambda cur: lambda values: Row(zip([d.name for d in cur.description],values)) if cur.description else values
    return self
  return Conn()
 c=sqlite3.connect(DB,timeout=15); c.row_factory=sqlite3.Row; return c
with db() as c:
 c.executescript('''CREATE TABLE IF NOT EXISTS sessions(s TEXT PRIMARY KEY,role TEXT,guest INTEGER, demo INTEGER, referral INTEGER DEFAULT 200, regular INTEGER DEFAULT 150, threshold INTEGER DEFAULT 3); CREATE TABLE IF NOT EXISTS guests(s TEXT,id INTEGER,name TEXT,ref INTEGER, PRIMARY KEY(s,id)); CREATE TABLE IF NOT EXISTS visits(s TEXT,id TEXT,guest INTEGER,start INTEGER,finish INTEGER, PRIMARY KEY(s,id)); CREATE UNIQUE INDEX IF NOT EXISTS active ON visits(s,guest) WHERE finish IS NULL; CREATE TABLE IF NOT EXISTS ledger(s TEXT,id TEXT,guest INTEGER,amount INTEGER,reason TEXT,event TEXT,at INTEGER, PRIMARY KEY(s,id)); CREATE TABLE IF NOT EXISTS accounts(s TEXT, guest INTEGER, login TEXT, hash TEXT, consent INTEGER, rules INTEGER, version TEXT, PRIMARY KEY(s,login)); CREATE TABLE IF NOT EXISTS payments(s TEXT,id TEXT,guest INTEGER,price INTEGER,service TEXT,status TEXT, PRIMARY KEY(s,id)); CREATE TABLE IF NOT EXISTS reviews(s TEXT,guest INTEGER,body TEXT, PRIMARY KEY(s,guest));''')
with db() as c:
 c.executescript("CREATE TABLE IF NOT EXISTS auth_tokens(token TEXT PRIMARY KEY, workspace TEXT, role TEXT, guest INTEGER, expires INTEGER); CREATE TABLE IF NOT EXISTS operators(login TEXT PRIMARY KEY, hash TEXT, role TEXT); CREATE TABLE IF NOT EXISTS notices(s TEXT,id TEXT,body TEXT,at INTEGER,PRIMARY KEY(s,id));")
def referral_code(c,s,g):
 existing=c.execute('SELECT code FROM referral_codes WHERE s=? AND guest=?',(s,g)).fetchone()
 if existing: return existing[0]
 while True:
  code=''.join(secrets.choice('ABCDEFGHJKLMNPQRSTUVWXYZ23456789') for _ in range(6))
  if not c.execute('SELECT 1 FROM referral_codes WHERE code=?',(code,)).fetchone():
   c.execute('INSERT INTO referral_codes VALUES(?,?,?)',(s,g,code)); return code
with db() as c:
 c.execute('BEGIN IMMEDIATE')
 c.execute('CREATE TABLE IF NOT EXISTS referral_codes(s TEXT,guest INTEGER,code TEXT UNIQUE,PRIMARY KEY(s,guest))')
 c.execute('CREATE TABLE IF NOT EXISTS referral_settings(s TEXT PRIMARY KEY, welcome INTEGER NOT NULL)')
 for x in list(c.execute('SELECT s,id FROM guests')): referral_code(c,x[0],x[1])
def password_hash(password):
 salt=secrets.token_hex(16); return salt+':'+hashlib.scrypt(password.encode(),salt=bytes.fromhex(salt),n=16384,r=8,p=1).hex()
def verify(password,stored):
 if len(password)>128: return False
 salt,digest=stored.split(':'); return hmac.compare_digest(hashlib.scrypt(password.encode(),salt=bytes.fromhex(salt),n=16384,r=8,p=1).hex(),digest)
with db() as c:
 c.execute('BEGIN IMMEDIATE')
 c.execute("INSERT OR IGNORE INTO sessions(s,role,guest,demo) VALUES('club','guest',0,0)")
 for role in ('staff','admin'):
  pw=os.getenv(role.upper()+'_PASSWORD')
  if pw and len(pw)>=12: c.execute('INSERT OR IGNORE INTO operators VALUES(?,?,?)',(role,password_hash(pw),role))
def rows(c,q,args): return [dict(r) for r in c.execute(q,args)]
def balance(c,s,g): return c.execute('SELECT COALESCE(SUM(amount),0) FROM ledger WHERE s=? AND guest=?',(s,g)).fetchone()[0]
def award(c,s,g,key,amount,reason,event): c.execute('INSERT OR IGNORE INTO ledger VALUES(?,?,?,?,?,?,?)',(s,key,g,amount,reason,event,int(time.time())))
def create(c,demo):
 s=secrets.token_urlsafe(32); c.execute('INSERT INTO sessions(s,role,guest,demo) VALUES(?,?,?,?)',(s,'guest',1,demo)); c.execute('INSERT INTO guests VALUES(?,?,?,NULL)',(s,1,'Анна • 9 часов' if demo else 'Гость')); 
 if demo:
  c.execute('INSERT INTO guests VALUES(?,?,?,NULL)',(s,2,'Михаил • приглашает')); c.execute('INSERT INTO visits VALUES(?,?,?,?,?)',(s,'seed',1,1700000000,1700032400))
 for x in list(c.execute("SELECT id FROM guests WHERE s=?",(s,))): referral_code(c,s,x[0])
 return s
def action(c,s,a,p):
 session=dict(c.execute('SELECT * FROM sessions WHERE s=?',(s,)).fetchone()); role=session['role']; g=int(p.get('guest',session['guest'])); now=int(time.time()); key=str(p.get('key',''))
 def require(*roles):
  if role not in roles: raise ValueError('Недостаточно прав')
 def guest():
  if not c.execute('SELECT 1 FROM guests WHERE s=? AND id=?',(s,g)).fetchone(): raise ValueError('Гость не найден')
 if a=='role':
  if not session['demo']: raise ValueError('Смена роли только в демо')
  r=p['role']; assert r in ('guest','staff','admin'); guest(); c.execute('UPDATE sessions SET role=?,guest=? WHERE s=?',(r,g,s))
 elif a=='register':
  if not session['demo'] and not p.get('_public'): raise ValueError('Регистрация через экран входа')
  if p.get('consent') is not True or p.get('rules') is not True: raise ValueError('Подтвердите оба документа')
  login=str(p.get('login','')).strip().lower(); password=str(p.get('password',''))
  if not login.startswith('demo-') or len(login)>60 or len(password)<10 or len(password)>128: raise ValueError('Логин demo-… и пароль от 10 символов')
  if c.execute('SELECT 1 FROM accounts WHERE s=? AND login=?',(s,login)).fetchone(): raise ValueError('Логин занят')

  require('guest','staff'); name=str(p['name']).strip(); ref=None; code=str(p.get('ref') or '').strip().upper()
  if code:
   match=c.execute('SELECT guest FROM referral_codes WHERE s=? AND code=?',(s,code)).fetchone()
   if not match: raise ValueError('Код приглашения не найден')
   ref=match[0]
  if not name or len(name)>100: raise ValueError('Введите имя')
  if ref and not c.execute('SELECT 1 FROM guests WHERE s=? AND id=?',(s,ref)).fetchone(): raise ValueError('Приглашение не найдено')
  g=c.execute('SELECT COALESCE(MAX(id),0)+1 FROM guests WHERE s=?',(s,)).fetchone()[0]; c.execute('INSERT INTO guests VALUES(?,?,?,?)',(s,g,name,ref)); c.execute('UPDATE sessions SET guest=? WHERE s=?',(g,s)); referral_code(c,s,g)
  salt=secrets.token_hex(16); digest=hashlib.scrypt(password.encode(),salt=bytes.fromhex(salt),n=16384,r=8,p=1).hex(); c.execute('INSERT INTO accounts VALUES(?,?,?,?,?,?,?)',(s,g,login,salt+':'+digest,now,now,'demo-1'))
 elif a=='login':
  require('guest'); account=c.execute('SELECT * FROM accounts WHERE s=? AND login=?',(s,str(p.get('login','')).lower())).fetchone(); password=str(p.get('password',''))
  if not account or len(password)>128: raise ValueError('Неверные данные')
  salt,digest=account['hash'].split(':'); actual=hashlib.scrypt(password.encode(),salt=bytes.fromhex(salt),n=16384,r=8,p=1).hex()
  if not hmac.compare_digest(actual,digest): raise ValueError('Неверные данные')
  c.execute('UPDATE sessions SET guest=? WHERE s=?',(account['guest'],s))
 elif a=='request':
  require('guest'); g=session['guest'];
  if not key or len(key)>80 or not all(x.isalnum() or x=='-' for x in key): raise ValueError('Некорректный ключ')
  catalog={'game':('Игровая зона',500),'console':('Консольная зона',200)}; service,price=catalog[p['service']]
  if balance(c,s,g)<price: raise ValueError('Недостаточно бонусов')
  c.execute('INSERT OR IGNORE INTO payments VALUES(?,?,?,?,?,?)',(s,key,g,price,service,'pending'))
 elif a=='start':
  require('staff'); guest(); c.execute('INSERT INTO visits VALUES(?,?,?,?,NULL)',(s,secrets.token_hex(8),g,now))
 elif a=='finish':
  require('staff'); v=c.execute('SELECT * FROM visits WHERE s=? AND id=?',(s,p['visit'])).fetchone()
  if not v: raise ValueError('Визит не найден')
  if v['finish'] is not None: return
  g=v['guest']; end=v['start']+3600 if session['demo'] and p.get('hour') else now
  c.execute('UPDATE visits SET finish=? WHERE s=? AND id=?',(end,s,v['id'])); total,n=tuple(c.execute('SELECT COALESCE(SUM(finish-start),0),COUNT(*) FROM visits WHERE s=? AND guest=? AND finish IS NOT NULL',(s,g)).fetchone().values()) if URL else c.execute('SELECT COALESCE(SUM(finish-start),0),COUNT(*) FROM visits WHERE s=? AND guest=? AND finish IS NOT NULL',(s,g)).fetchone()
  for i in range(1,total//36000+1): award(c,s,g,f'hours:{g}:{i}',500,'10 часов',v['id'])
  ref=c.execute('SELECT ref FROM guests WHERE s=? AND id=?',(s,g)).fetchone()[0]
  if ref and n==1:
   welcome=c.execute('SELECT welcome FROM referral_settings WHERE s=?',(s,)).fetchone()
   award(c,s,ref,f'ref:{g}',session['referral'],'Первый визит друга',v['id'])
   award(c,s,g,f'welcome:{g}',welcome[0] if welcome else 100,'Бонус по приглашению',v['id'])
  for i in range(1,n//session['threshold']+1): award(c,s,g,f'regular:{g}:{i}',session['regular'],'Регулярные визиты',v['id'])
 elif a=='pay':
  require('staff'); guest();
  payment=c.execute('SELECT * FROM payments WHERE s=? AND id=?',(s,key)).fetchone()
  if not payment: raise ValueError('Заявка не найдена')
  if payment['status']=='paid': return
  g=payment['guest']; price=payment['price']
  if balance(c,s,g)<price: raise ValueError('Недостаточно бонусов')
  award(c,s,g,'pay:'+key,-price,payment['service'],key); c.execute("UPDATE payments SET status='paid' WHERE s=? AND id=?",(s,key))
 elif a=='review':
  require('guest'); g=session['guest']; body=str(p['body']).strip()
  if not body: raise ValueError('Введите отзыв')
  c.execute('INSERT OR IGNORE INTO reviews VALUES(?,?,?)',(s,g,body)); award(c,s,g,f'review:{g}',100,'Отзыв',f'review:{g}')
 elif a=='adjust':
  require('admin'); guest(); amount=int(p['amount']); reason=str(p['reason']).strip()
  if not reason or not amount or abs(amount)>100000 or balance(c,s,g)+amount<0: raise ValueError('Проверьте сумму и основание')
  award(c,s,g,'adjust:'+secrets.token_hex(12),amount,'Корректировка: '+reason[:200],'admin')
 elif a=='notice':
  require('admin'); body=str(p['body']).strip()
  if not body or len(body)>500: raise ValueError('Введите сообщение до 500 символов')
  c.execute('INSERT INTO notices VALUES(?,?,?,?)',(s,secrets.token_hex(12),body,now))
 elif a=='rules':
  require('admin'); vals=[int(p[x]) for x in ('referral','regular','threshold')];
  if min(vals)<1 or max(vals)>100000: raise ValueError('Недопустимое значение')
  c.execute('UPDATE sessions SET referral=?,regular=?,threshold=? WHERE s=?',(*vals,s))
  welcome=int(p.get('welcome',100))
  if not 1<=welcome<=100000: raise ValueError('Недопустимая награда друга')
  c.execute('INSERT INTO referral_settings VALUES(?,?) ON CONFLICT(s) DO UPDATE SET welcome=excluded.welcome',(s,welcome))
 else: raise ValueError('Неизвестная операция')
def state(c,s):
 ss=dict(c.execute('SELECT * FROM sessions WHERE s=?',(s,)).fetchone()); ss.pop('s'); g=ss['guest']; guestonly=ss['role']=='guest'; guests=rows(c,'SELECT id,name,ref FROM guests WHERE s=?'+(' AND id=?' if guestonly else ''),(s,g) if guestonly else (s,));
 welcome=c.execute('SELECT welcome FROM referral_settings WHERE s=?',(s,)).fetchone(); ss['welcome']=welcome[0] if welcome else 100
 for x in guests:
  x['code']=referral_code(c,s,x['id'])
  x['invited']=c.execute('SELECT COUNT(*) FROM guests WHERE s=? AND ref=?',(s,x['id'])).fetchone()[0]
  x['converted']=c.execute('SELECT COUNT(*) FROM guests WHERE s=? AND ref=? AND EXISTS (SELECT 1 FROM visits WHERE visits.s=guests.s AND visits.guest=guests.id AND finish IS NOT NULL)',(s,x['id'])).fetchone()[0]
  x['earned']=c.execute("SELECT COALESCE(SUM(amount),0) FROM ledger WHERE s=? AND guest=? AND reason='Первый визит друга'",(s,x['id'])).fetchone()[0]
  x['balance']=balance(c,s,x['id'])
  if ss['role']=='admin':
   acc=c.execute('SELECT login,consent,rules,version FROM accounts WHERE s=? AND guest=?',(s,x['id'])).fetchone()
   if acc: x.update(dict(acc))
 return dict(demo_progress=dict(registered=c.execute('SELECT COUNT(*) FROM guests WHERE s=? AND ref IS NOT NULL',(s,)).fetchone()[0], rewarded=c.execute("SELECT COUNT(*) FROM ledger WHERE s=? AND reason='Первый визит друга'",(s,)).fetchone()[0], hours=c.execute("SELECT COUNT(*) FROM ledger WHERE s=? AND reason='10 часов'",(s,)).fetchone()[0], paid=c.execute("SELECT COUNT(*) FROM payments WHERE s=? AND status='paid'",(s,)).fetchone()[0]) if ss['demo'] else None,notices=rows(c,"SELECT body,at FROM notices WHERE s=? ORDER BY at DESC",(s,)),session=ss,guests=guests,payments=rows(c,"SELECT * FROM payments WHERE s=?"+(" AND guest=?" if guestonly else ""),(s,g) if guestonly else (s,)),visits=rows(c,'SELECT id,guest,start,finish FROM visits WHERE s=?'+(' AND guest=?' if guestonly else ''),(s,g) if guestonly else (s,)),ledger=rows(c,'SELECT id,guest,amount,reason,event,at FROM ledger WHERE s=?'+(' AND guest=?' if guestonly else '')+' ORDER BY at DESC',(s,g) if guestonly else (s,)))
class Handler(BaseHTTPRequestHandler):
 def do_GET(self):
  if urlsplit(self.path).path=='/admin.js': self.send_response(200); self.send_header('Content-Type','application/javascript; charset=utf-8'); self.end_headers(); self.wfile.write(Path(__file__).with_name('admin.js').read_bytes()); return
  if urlsplit(self.path).path=='/': self.send_response(200); self.send_header('Content-Type','text/html; charset=utf-8'); self.end_headers(); self.wfile.write(Path(__file__).with_name('index.html').read_bytes()); return
  path=urlsplit(self.path).path.strip('/')
  if path in ('consent','rules','privacy','terms','marketing','cookies','staff-policy'):
   body=Path(__file__).with_name('legal').joinpath(path+'.html').read_bytes(); self.send_response(200); self.send_header('Content-Type','text/html; charset=utf-8'); self.end_headers(); self.wfile.write(body); return
  self.send_error(404)
 def do_POST(self):
  if self.headers.get('Content-Type','').split(';')[0]!='application/json' or self.headers.get('Sec-Fetch-Site')=='cross-site' or not 0<=int(self.headers.get('Content-Length','0'))<=16384: self.send_error(400); return
  self.api()
 def api(self):
  cookie=SimpleCookie(self.headers.get('Cookie','')); s=cookie['sid'].value if 'sid' in cookie else ''; status=200
  try:
   with db() as c:
    c.execute('BEGIN IMMEDIATE'); p=json.loads(self.rfile.read(int(self.headers.get('Content-Length',0))) or '{}'); a=self.path.split('/')[-1]
    token=s; auth=c.execute('SELECT * FROM auth_tokens WHERE token=? AND expires>?',(token,int(time.time()))).fetchone()
    if a=='logout':
     c.execute('DELETE FROM auth_tokens WHERE token=?',(token,)); s=''; result={'logout':True}
    elif a=='demo':
     c.execute('DELETE FROM auth_tokens WHERE token=?',(token,))
     workspace=create(c,1); s=secrets.token_urlsafe(32); c.execute('INSERT INTO auth_tokens VALUES(?,?,?,?,?)',(s,workspace,'guest',1,int(time.time())+86400)); result=state(c,workspace)
    elif a in ('register','login') and (not auth or not p.get('inside')):
     workspace='club'; c.execute("UPDATE sessions SET role='guest',guest=0 WHERE s=?",(workspace,))
     if a=='register':
      p['_public']=True; action(c,workspace,a,p); role='guest'; g=c.execute('SELECT guest FROM sessions WHERE s=?',(workspace,)).fetchone()[0]
     else:
      login=str(p.get('login','')).lower(); op=c.execute('SELECT * FROM operators WHERE login=?',(login,)).fetchone()
      if op and verify(str(p.get('password','')),op['hash']): role=op['role']; g=0
      else:
       action(c,workspace,a,p); role='guest'; g=c.execute('SELECT guest FROM sessions WHERE s=?',(workspace,)).fetchone()[0]
     c.execute('DELETE FROM auth_tokens WHERE token=?',(token,)); s=secrets.token_urlsafe(32); c.execute('INSERT INTO auth_tokens VALUES(?,?,?,?,?)',(s,workspace,role,g,int(time.time())+86400)); c.execute('UPDATE sessions SET role=?,guest=? WHERE s=?',(role,g,workspace)); result=state(c,workspace)
    elif auth:
     workspace=auth['workspace']; demo=c.execute('SELECT demo FROM sessions WHERE s=?',(workspace,)).fetchone()[0]
     if not demo: c.execute('UPDATE sessions SET role=?,guest=? WHERE s=?',(auth['role'],auth['guest'],workspace))
     if a in ('register','login') and not demo: raise ValueError('Недоступно')
     if a!='state': action(c,workspace,a,p)
     result=state(c,workspace)
    else: raise ValueError('Войдите в аккаунт')
  except (ValueError,KeyError,AssertionError,sqlite3.IntegrityError) as e: status=400; result={'error':str(e) if isinstance(e,ValueError) else 'Недопустимое действие'}
  except Exception: status=500; result={'error':'Ошибка сервера'}
  self.send_response(status); self.send_header('Content-Type','application/json; charset=utf-8'); self.send_header('Cache-Control','no-store'); self.send_header('X-Content-Type-Options','nosniff'); self.send_header('Set-Cookie',f'sid={s}; HttpOnly; SameSite=Strict; Path=/'+('; Secure' if URL else ''));  self.end_headers(); self.wfile.write(json.dumps(result,ensure_ascii=False).encode())
if __name__=='__main__': ThreadingHTTPServer(('0.0.0.0',int(os.getenv('PORT','8000'))),Handler).serve_forever()
