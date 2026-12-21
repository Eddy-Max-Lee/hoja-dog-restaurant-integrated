"""Run against a local started mock server. Never sends a real call."""
import asyncio, os
from datetime import datetime,timedelta
from zoneinfo import ZoneInfo
import httpx
from mcp import ClientSession
from mcp.client.streamable_http import streamable_http_client

async def main():
    url=os.environ.get('MCP_URL','http://127.0.0.1:8790/mcp');token=os.environ['MCP_TOKEN']
    async with httpx.AsyncClient(trust_env=False) as raw:
        r=await raw.post(url,json={'jsonrpc':'2.0','method':'tools/list','id':1});assert r.status_code==401,r.text
    async with httpx.AsyncClient(headers={'Authorization':'Bearer '+token},timeout=10,trust_env=False) as client:
        async with streamable_http_client(url,http_client=client) as (read,write,_):
            async with ClientSession(read,write) as session:
                await session.initialize()
                tools=await session.list_tools();assert {x.name for x in tools.tools}=={'capabilities','prepare_call','start_call','get_call'}
                status=(await session.call_tool('capabilities',{})).structuredContent;assert status['provider']=='mock',status
                plan=(await session.call_tool('prepare_call',dict(mode='test',phone='0912345678',store='測試',item='飲料',quantity=1,sweetness='無糖',ice='少冰',accept_fixed=True,pickup_at=(datetime.now(ZoneInfo('Asia/Taipei'))+timedelta(hours=1)).isoformat(),budget_ntd=100,unit_price_ntd=99))).structuredContent
                assert plan['status']=='prepared',plan
                call=(await session.call_tool('start_call',{'plan_id':plan['plan_id'],'confirm':True})).structuredContent
                assert call['status']=='mock_completed' and not call['real_call_attempted'],call
                result=(await session.call_tool('get_call',{'plan_id':plan['plan_id']})).structuredContent
                assert result==call
                print('PASS: unauthorized HTTP blocked; MCP initialize/list/prepare/start/get succeeded (mock only).')

if __name__=='__main__':asyncio.run(main())
