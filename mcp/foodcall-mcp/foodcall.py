"""Single-user Taiwan phone-ordering MVP. No live call at import or planning."""
import base64
import hashlib
import hmac
import json
import os
import re
import secrets
import sqlite3
import sys
import time
import uuid
import xml.etree.ElementTree as ET
from contextlib import contextmanager
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

import httpx
import jwt
from mcp.server.fastmcp import FastMCP
from mcp.server.transport_security import TransportSecuritySettings
from mcp.types import ToolAnnotations
from starlette.requests import Request
from starlette.responses import JSONResponse, Response
from urllib.parse import urlsplit
from typing import Any

TZ = ZoneInfo('Asia/Taipei')
DB = os.getenv('DB_PATH', './foodcall.sqlite3')
BASE = os.getenv('PUBLIC_BASE_URL', 'http://127.0.0.1:8790').rstrip('/')
PROVIDER = os.getenv('PROVIDER', 'mock')
TOKEN = os.getenv('MCP_TOKEN', '')
SID = os.getenv('TWILIO_ACCOUNT_SID', '')
AUTH = os.getenv('TWILIO_AUTH_TOKEN', '')
FROM = os.getenv('TWILIO_FROM', '')
ISSUER = os.getenv('OAUTH_ISSUER', '')
JWKS = os.getenv('OAUTH_JWKS_URL', '')
SUBJECT = os.getenv('OAUTH_SUBJECT', '')
SCOPE = os.getenv('OAUTH_SCOPE', 'foodcall')
VOICE = os.getenv('TTS_VOICE', 'Google.cmn-TW-Standard-A')
TTS = os.getenv('TTS_LANGUAGE', 'cmn-TW')
STT = os.getenv('STT_LANGUAGE', 'cmn-Hant-TW')
MAX_DAY = int(os.getenv('MAX_LIVE_CALLS_PER_DAY', '5'))
TERMINAL = {'completed','busy','failed','no-answer','canceled','mock_completed'}
ACTIVE = {'dispatching','queued','initiated','ringing','in-progress','submission_unknown'}
RESOURCE = BASE + '/mcp'
METADATA = BASE + '/.well-known/oauth-protected-resource/mcp'


def now(): return int(time.time())


def normalize(phone):
    n = re.sub(r'[\s()-]', '', phone)
    if n.startswith('0'): n = '+886' + n[1:]
    if n.startswith('+886800') or not re.fullmatch(r'\+886(?:9\d{8}|2\d{8}|[3-8]\d{7})', n):
        raise ValueError('只接受台灣手機或一般市話，請提供 09…、02… 或 +886…')
    return n


def allowlist(key):
    return {normalize(x.strip()) for x in os.getenv(key,'').split(',') if x.strip()}


@contextmanager
def db():
    c = sqlite3.connect(DB, timeout=10)
    c.row_factory = sqlite3.Row
    try:
        c.execute('PRAGMA busy_timeout=10000')
        c.execute('BEGIN IMMEDIATE')
        c.execute('''CREATE TABLE IF NOT EXISTS calls (
          id TEXT PRIMARY KEY, created INTEGER, provider TEXT, spec TEXT,
          status TEXT, sid TEXT, stage TEXT DEFAULT 'initial', result TEXT DEFAULT 'pending',
          transcript TEXT DEFAULT '[]', approved_hash TEXT, quote INTEGER, effective TEXT,
          dispatched INTEGER, last_seq INTEGER DEFAULT -1)''')
        yield c
        c.commit()
    except BaseException:
        c.rollback(); raise
    finally: c.close()


def get(c, id):
    r = c.execute('SELECT * FROM calls WHERE id=?', (id,)).fetchone()
    if not r: raise ValueError('找不到訂餐計畫')
    return r


def view(r):
    s = json.loads(r['spec'])
    return {'plan_id':r['id'],'mode':s['mode'],'provider':r['provider'],
            'order':s,'status':r['status'],'result':r['result'],
            'quoted_price_ntd':r['quote'],'effective_customization':r['effective'],
            'carrier_call_id':r['sid'],'transcript':json.loads(r['transcript']),
            'expires_at':datetime.fromtimestamp(r['created']+600,TZ).isoformat(),
            'real_call_attempted':r['provider']=='twilio' and r['dispatched'] is not None,
            'note':'mock 完全不撥號；carrier completed 不代表店家已接單。'}


def sanitize(s, n):
    s=s.strip()
    if not s or len(s)>n or any(ord(i)<32 for i in s): raise ValueError('欄位為空或過長')
    return s


def prepare(mode, phone, store, item, quantity, sweetness, ice, accept_fixed, pickup_at, budget_ntd, unit_price_ntd, pickup_name):
    if mode not in ('test','order'): raise ValueError('mode 必須為 test 或 order')
    phone=normalize(phone)
    if not 1<=quantity<=10 or not 1<=unit_price_ntd<=1000 or not 1<=budget_ntd<=5000: raise ValueError('數量或金額超出限制')
    if quantity*unit_price_ntd>budget_ntd: raise ValueError('預估價格超過預算')
    pickup=datetime.fromisoformat(pickup_at)
    if pickup.tzinfo is None: raise ValueError('取餐時間必須包含時區，例如 +08:00')
    pickup=pickup.astimezone(TZ)
    if mode=='order' and not datetime.now(TZ)<pickup<datetime.now(TZ)+timedelta(days=2): raise ValueError('正式取餐時間須為未來 48 小時內')
    spec={'mode':mode,'phone':phone,'store':sanitize(store,60),'item':sanitize(item,60),'quantity':quantity,
          'sweetness':sanitize(sweetness,20),'ice':sanitize(ice,20),'accept_fixed':accept_fixed,
          'pickup_at':pickup.isoformat(),'budget_ntd':budget_ntd,'unit_price_ntd':unit_price_ntd,
          'pickup_name':sanitize(pickup_name,24) if pickup_name.strip() else ''}
    id=str(uuid.uuid4())
    with db() as c:
        c.execute('INSERT INTO calls (id,created,provider,spec,status) VALUES (?,?,?,?,?)',(id,now(),PROVIDER,json.dumps(spec,ensure_ascii=False),'prepared'))
        out=view(get(c,id))
    out['confirmation_required']='從使用者取得明確同意，再執行 start_call。所有真實電話均需由 VPS 操作者核發一次性核准碼。'
    return out


def arm(id):
    code=secrets.token_urlsafe(18)
    with db() as c:
        r=get(c,id)
        if r['status']!='prepared' or now()>r['created']+600: raise ValueError('計畫已失效或已提交')
        c.execute('UPDATE calls SET approved_hash=? WHERE id=?',(hashlib.sha256(code.encode()).hexdigest(),id))
    return code


def verify_live(s, r, approval_code):
    if not (SID and AUTH and FROM and BASE.startswith('https://')): raise ValueError('Twilio 帳號、主叫號碼、HTTPS webhook 尚未設定')
    if s['mode']=='test':
        if s['phone'] not in allowlist('TEST_ALLOWLIST'): raise ValueError('測試號碼未列入 TEST_ALLOWLIST')
    else:
        if os.getenv('ENABLE_REAL_ORDERS','false').lower()!='true': raise ValueError('正式訂餐預設關閉')
        if s['phone'] not in allowlist('ORDER_ALLOWLIST'): raise ValueError('門市未列入 ORDER_ALLOWLIST')
        if datetime.fromisoformat(s['pickup_at'])<=datetime.now(TZ): raise ValueError('取餐時間已過')
    if not r['approved_hash'] or not hmac.compare_digest(r['approved_hash'],hashlib.sha256(approval_code.encode()).hexdigest()):
        raise ValueError('真實電話需操作者一次性核准碼')


async def dispatch(id, confirm, approval_code=''):
    if confirm is not True: raise ValueError('須使用者明確確認')
    with db() as c:
        r=get(c,id); s=json.loads(r['spec'])
        if r['status']!='prepared': return view(r) # replay cannot create a second call
        if now()>r['created']+600: raise ValueError('計畫已逾時，重新確認')
        if r['provider']!=PROVIDER or PROVIDER not in ('mock','twilio'): raise ValueError('provider 已改變或不支援，重新確認')
        if PROVIDER=='mock':
            c.execute('UPDATE calls SET status=?,result=?,transcript=? WHERE id=?',('mock_completed','simulated_only',json.dumps([{'speaker':'system','text':'本機模擬：沒有電話、沒有訂單。'}],ensure_ascii=False),id))
            return view(get(c,id))
        verify_live(s,r,approval_code)
        day_start=int(datetime.now(TZ).replace(hour=0,minute=0,second=0,microsecond=0).timestamp())
        if c.execute('SELECT count(*) FROM calls WHERE dispatched>=? AND provider=?',(day_start,'twilio')).fetchone()[0]>=MAX_DAY: raise ValueError('已達每日撥號上限')
        if c.execute('SELECT count(*) FROM calls WHERE status IN (%s)'%','.join('?'*len(ACTIVE)),tuple(ACTIVE)).fetchone()[0]: raise ValueError('有進行中或送出結果不明的電話，請先人工核對')
        c.execute('UPDATE calls SET status=?,dispatched=?,approved_hash=NULL WHERE id=?',('dispatching',now(),id))
    params=[('To',s['phone']),('From',FROM),('Url',f'{BASE}/voice/{id}/initial'),('Method','POST'),('StatusCallback',f'{BASE}/status/{id}'),('StatusCallbackMethod','POST'),('Timeout','25'),('TimeLimit','180'),('Record','false')]
    params += [('StatusCallbackEvent',x) for x in ('initiated','ringing','answered','completed')]
    from urllib.parse import urlencode
    try:
        async with httpx.AsyncClient(timeout=12) as client:
            response=await client.post(f'https://api.twilio.com/2010-04-01/Accounts/{SID}/Calls.json',auth=(SID,AUTH),content=urlencode(params),headers={'Content-Type':'application/x-www-form-urlencoded'})
        if response.status_code>=500: raise RuntimeError('carrier response uncertain')
        if response.status_code>=400:
            with db() as c:
                c.execute('UPDATE calls SET status=?,result=? WHERE id=? AND status=?',('failed','carrier_rejected',id,'dispatching'))
                return view(get(c,id))
        call_sid=response.json()['sid']
        with db() as c:
            c.execute('UPDATE calls SET sid=COALESCE(sid,?),status=CASE WHEN status=? THEN ? ELSE status END WHERE id=?',(call_sid,'dispatching','queued',id))
            return view(get(c,id))
    except Exception:
        with db() as c:
            c.execute('UPDATE calls SET status=?,result=? WHERE id=? AND status=?',('submission_unknown','manual_reconciliation_required',id,'dispatching'))
            return view(get(c,id))


# Minimal fixed-grammar dialog: unknown or negative input never advances commitment.
def yes(text):
    t=re.sub(r'[\s，。！？、,.!?]','',text)
    if t in {'沒問題','没问题'}: return True
    if re.search(r'不|沒|無法|沒有|抱歉|不能|不行|卖完|賣完',t): return False
    return t in {'可以','可以的','有','有的','好','好的','沒問題','没问题','是','是的','確定','確認','接單成功','已接單','預訂成功','听得清楚','聽得清楚','聽得到','听得到','成功'}


def no(text): return bool(re.fullmatch(r'(不可以|不行|不能|沒有|沒有了|没有|賣完了|售完|無法|不支援|不行喔)[。！\s]*',text))


def price(text):
    t=re.sub(r'[\s，。,.]','',text)
    m=re.fullmatch(r'(?:總共|總計|一共|共|是)?([0-9]{1,4}|[零一二兩三四五六七八九十百千]{1,8})(?:元|塊|塊錢|元整)?',t)
    if not m: return None
    v=m.group(1)
    if v.isdigit(): return int(v)
    digit={'零':0,'一':1,'二':2,'兩':2,'三':3,'四':4,'五':5,'六':6,'七':7,'八':8,'九':9}; units={'十':10,'百':100,'千':1000}
    total=0; tmp=None
    for x in v:
        if x in digit:
            if tmp is not None: return None
            tmp=digit[x]
        else:
            total+=(tmp if tmp is not None else 1)*units[x];tmp=None
    return total+(tmp or 0)


def when(s):
    d=datetime.fromisoformat(s['pickup_at']).astimezone(TZ)
    return f'{d.month}月{d.day}日{d.hour}點{d.minute:02d}分'


def utterance(stage,s,effective=None,quote=None):
    q=f"{s['item']} {s['quantity']}杯"
    return {
        'test':'您好，我是自動語音助理。這是電話功能測試，不是正式訂單。若聲音清楚，請說聽得清楚。',
        'available':f'您好，我是代客的 AI 語音助理。先詢問，不要先下單。請問目前有{q}嗎？請回答有或沒有。',
        'custom':f"請問可以做{s['sweetness']}、{s['ice']}嗎？請回答可以或不可以。",
        'fixed':'那請問可以依飲品固定比例製作嗎？請回答可以或不可以。',
        'price':f'請問{q}總共多少元？請只回答金額。',
        'pickup':f'請問能在{when(s)}門市自取嗎？請回答可以或不可以。',
        'commit':f"那我正式預訂{q}，{effective}，總價{quote}元，{when(s)}門市自取。"+ (f"取餐姓名{s['pickup_name']}。" if s['pickup_name'] else '') +'請問確認接單了嗎？請回答已接單或不行。',
    }.get(stage,'')


def transition(stage,text,s,effective,quote):
    # return next stage, result, effective customization, price, ending speech
    stop=('end','not_ordered',effective,quote,'抱歉，無法確認訂餐條件，先不訂購，謝謝。')
    if stage=='test': return ('end','test_heard' if yes(text) else 'test_unconfirmed',effective,quote,'謝謝，這只是測試，沒有下單。再見。')
    if stage=='available': return ('custom','pending',effective,quote,'') if yes(text) else stop
    if stage=='custom':
        if yes(text): return ('price','pending',s['sweetness']+'、'+s['ice'],quote,'')
        if no(text) and s['accept_fixed']: return ('fixed','pending',effective,quote,'')
        return stop
    if stage=='fixed': return ('price','pending','店家固定比例',quote,'') if yes(text) else stop
    if stage=='price':
        p=price(text)
        return ('pickup','pending',effective,p,'') if p is not None and 0<p<=s['budget_ntd'] else stop
    if stage=='pickup':
        if yes(text) and datetime.fromisoformat(s['pickup_at'])>datetime.now(TZ): return ('commit','commit_sent',effective,quote,'')
        return stop
    if stage=='commit':
        accepted=re.sub(r'[\s，。！？、,.!?]','',text) in {'已接單','接單成功','預訂成功','已預訂','已經接單'}
        return ('end','store_reported_accepted' if accepted else 'commit_outcome_uncertain',effective,quote,'謝謝。' if accepted else '謝謝，接單結果不清楚，會請本人再確認。')
    return stop


def twiml(speech,action=None):
    root=ET.Element('Response')
    parent=ET.SubElement(root,'Gather',{'input':'speech','language':STT,'timeout':'5','speechTimeout':'auto','action':action,'method':'POST','actionOnEmptyResult':'true'}) if action else root
    ET.SubElement(parent,'Say',{'language':TTS,'voice':VOICE}).text=speech
    if not action: ET.SubElement(root,'Hangup')
    return Response(ET.tostring(root,encoding='utf-8',xml_declaration=True),media_type='text/xml')


async def verified_form(request):
    if PROVIDER!='twilio' or not AUTH: return None
    form=await request.form()
    data={k:str(form[k]) for k in form}
    url=BASE+request.url.path+('?' + request.url.query if request.url.query else '')
    raw=url+''.join(k+v for k in sorted(form) for v in sorted(set(map(str,form.getlist(k)))))
    expected=base64.b64encode(hmac.new(AUTH.encode(),raw.encode(),hashlib.sha1).digest()).decode()
    if not hmac.compare_digest(expected,request.headers.get('X-Twilio-Signature','')) or data.get('AccountSid')!=SID: return None
    return data


def bind_sid(c,r,data):
    sid=data.get('CallSid','')
    if not re.fullmatch(r'CA[0-9a-fA-F]{32}',sid) or not r['dispatched'] or r['provider']!='twilio' or (r['sid'] and r['sid']!=sid): return False
    c.execute('UPDATE calls SET sid=COALESCE(sid,?) WHERE id=?',(sid,r['id']))
    return True


host=urlsplit(BASE).netloc
mcp=FastMCP('FoodCall Taiwan',instructions='先 prepare_call，顯示全部資料並讓本人確認；只有本人明確指示才 start_call。測試不成立真實訂單。',host='0.0.0.0',stateless_http=True,json_response=True,transport_security=TransportSecuritySettings(enable_dns_rebinding_protection=True,allowed_hosts=list(set([host,'localhost:*','127.0.0.1:*','localhost','127.0.0.1','app:8790'])),allowed_origins=[BASE,'https://chatgpt.com','http://localhost:*','http://127.0.0.1:*']))

@mcp.tool(structured_output=True,annotations=ToolAnnotations(readOnlyHint=True,openWorldHint=False))
def capabilities()->dict[str, Any]:
    """Check mock/live provider and whether actual orders are enabled; no call."""
    return {'provider':PROVIDER,'live_credentials_configured':bool(SID and AUTH and FROM and BASE.startswith('https://')),'real_orders_enabled':os.getenv('ENABLE_REAL_ORDERS','false').lower()=='true','max_live_calls_per_day':MAX_DAY,'phone_cost':'Live calls incur provider costs; not included in order budget.','voice':'Taiwan Mandarin; carrier/recognition must be live-tested.'}

@mcp.tool(structured_output=True,annotations=ToolAnnotations(readOnlyHint=False,destructiveHint=False,openWorldHint=False))
def prepare_call(mode:str,phone:str,store:str,item:str,quantity:int,sweetness:str,ice:str,accept_fixed:bool,pickup_at:str,budget_ntd:int,unit_price_ntd:int,pickup_name:str='')->dict[str, Any]:
    """Prepare test or order. No call. pickup_at is ISO 8601 with +08:00. Present the returned exact plan to the human before dispatch."""
    return prepare(mode,phone,store,item,quantity,sweetness,ice,accept_fixed,pickup_at,budget_ntd,unit_price_ntd,pickup_name)

@mcp.tool(structured_output=True,annotations=ToolAnnotations(readOnlyHint=False,destructiveHint=True,openWorldHint=True,idempotentHint=True))
async def start_call(plan_id:str,confirm:bool,approval_code:str='')->dict[str, Any]:
    """Place ONE approved call. Never call before explicit human authorization. Test does not order. Actual order requires an operator-issued code. Never auto-retry uncertain submission."""
    return await dispatch(plan_id,confirm,approval_code)

@mcp.tool(structured_output=True,annotations=ToolAnnotations(readOnlyHint=True,openWorldHint=False))
def get_call(plan_id:str)->dict[str, Any]:
    """Read a call's recorded state and transcript; never dials."""
    with db() as c: return view(get(c,plan_id))

@mcp.custom_route('/health',methods=['GET'])
async def health(request): return JSONResponse({'ok':True})

@mcp.custom_route('/.well-known/oauth-protected-resource/mcp',methods=['GET'])
@mcp.custom_route('/.well-known/oauth-protected-resource',methods=['GET'])
async def metadata(request):
    if not (ISSUER and JWKS and SUBJECT): return Response(status_code=404)
    return JSONResponse({'resource':RESOURCE,'authorization_servers':[ISSUER],'scopes_supported':[SCOPE],'bearer_methods_supported':['header']})

@mcp.custom_route('/voice/{id}/{stage}',methods=['POST'])
async def voice(request:Request):
    data=await verified_form(request)
    if data is None:return Response(status_code=403)
    id=request.path_params['id']; incoming=request.path_params['stage']
    with db() as c:
        r=get(c,id);s=json.loads(r['spec'])
        if not bind_sid(c,r,data):return Response(status_code=403)
        if incoming!=r['stage'] or r['status'] in TERMINAL:
            # A replay must not speak a second commitment or advance dialog.
            return twiml('通話狀態已變更，請本人確認。謝謝。')
        transcript=json.loads(r['transcript']);effective=r['effective'];quote=r['quote']
        if incoming=='initial':
            stage='test' if s['mode']=='test' else 'available'; result='pending'; end=''
        else:
            speech=data.get('SpeechResult','')[:500];transcript.append({'speaker':'recipient','text':speech})
            stage,result,effective,quote,end=transition(incoming,speech,s,effective,quote)
        spoken=end if stage=='end' else utterance(stage,s,effective,quote)
        transcript.append({'speaker':'agent','text':spoken})
        c.execute('UPDATE calls SET stage=?,result=?,effective=?,quote=?,transcript=? WHERE id=?',(stage,result,effective,quote,json.dumps(transcript,ensure_ascii=False),id))
    return twiml(spoken,None if stage=='end' else f'{BASE}/voice/{id}/{stage}')

@mcp.custom_route('/status/{id}',methods=['POST'])
async def status(request:Request):
    data=await verified_form(request)
    if data is None:return Response(status_code=403)
    id=request.path_params['id']; state=data.get('CallStatus','')
    if state not in TERMINAL|ACTIVE:return Response(status_code=400)
    try: seq=int(data.get('SequenceNumber','0'))
    except ValueError:return Response(status_code=400)
    with db() as c:
        r=get(c,id)
        if not bind_sid(c,r,data):return Response(status_code=403)
        if seq<=r['last_seq'] or r['status'] in TERMINAL:return Response(status_code=204)
        result=r['result']
        if state in TERMINAL:
            if result=='commit_sent':result='commit_outcome_uncertain'
            if result in ('pending','manual_reconciliation_required'):result='not_confirmed'
        c.execute('UPDATE calls SET status=?,result=?,last_seq=? WHERE id=?',(state,result,seq,id))
    return Response(status_code=204)


class AuthGate:
    """Fail closed: static token for Codex or validated JWT from external IdP."""
    def __init__(self,app): self.app=app;self.jwks=jwt.PyJWKClient(JWKS,timeout=5) if ISSUER and JWKS and SUBJECT else None
    async def __call__(self,scope,receive,send):
        if scope['type']!='http' or scope['path'].rstrip('/')!='/mcp':return await self.app(scope,receive,send)
        headers=dict(scope['headers']);auth=headers.get(b'authorization',b'').decode('latin1'); value=auth[7:] if auth.startswith('Bearer ') else ''
        valid=bool(value and len(TOKEN)>=32 and hmac.compare_digest(TOKEN.encode(),value.encode()))
        if not valid and value and self.jwks:
            try:
                import anyio
                def check():
                    key=self.jwks.get_signing_key_from_jwt(value).key
                    claims=jwt.decode(value,key,algorithms=['RS256'],audience=RESOURCE,issuer=ISSUER,options={'require':['exp','iss','aud','sub']})
                    return claims['sub']==SUBJECT and SCOPE in str(claims.get('scope','')).split()
                valid=await anyio.to_thread.run_sync(check)
            except Exception: valid=False
        if not valid:
            challenge='Bearer'+(f' resource_metadata="{METADATA}", scope="{SCOPE}"' if self.jwks else '')
            return await JSONResponse({'error':'unauthorized'},status_code=401,headers={'WWW-Authenticate':challenge})(scope,receive,send)
        return await self.app(scope,receive,send)

http_app = mcp.streamable_http_app()
if os.getenv("FOODCALL_LOCAL_OAUTH") == "true":
    if PROVIDER != "mock" or ISSUER != BASE or not (JWKS and SUBJECT):
        raise RuntimeError("Local FoodCall OAuth requires the Mock provider and canonical OAuth settings")
    from foodcall_oauth import oauth_routes
    http_app.router.routes.extend(oauth_routes(ISSUER, RESOURCE, SUBJECT, SCOPE))
app = AuthGate(http_app)

if __name__=='__main__':
    if len(sys.argv)==3 and sys.argv[1]=='approve':print(arm(sys.argv[2]))
    elif len(sys.argv)==3 and sys.argv[1]=='inspect':
        with db() as c:print(json.dumps(view(get(c,sys.argv[2])),ensure_ascii=False,indent=2))
    else:print('Usage: python foodcall.py approve|inspect PLAN_ID')
