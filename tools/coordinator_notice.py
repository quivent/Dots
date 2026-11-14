#!/usr/bin/env python3
"""Publish one explicit coordinator outcome using its existing scoped publisher.
Usage: --agent athena --request ORIGINAL_UUID --stage ready|completed|blocked
       --summary 'Public concise outcome' --message latest [--members id id]
Publish the written outcome in chat before calling. No turns or work are started.
"""
import argparse,json,os,sys,time,urllib.request,urllib.error,uuid
from pathlib import Path

def main():
 p=argparse.ArgumentParser(description=__doc__);p.add_argument('--agent',choices=['athena','soren','dot'],required=True);p.add_argument('--request',required=True);p.add_argument('--stage',choices=['ready','completed','blocked'],required=True);p.add_argument('--summary',required=True);p.add_argument('--message',default='latest');p.add_argument('--members',nargs='*',default=[]);args=p.parse_args();request=str(uuid.UUID(args.request))
 if sys.platform=='darwin':
  config=Path.home()/'.local/share/dots/vmfactory-builder-crew.json'
  if config.stat().st_mode&0o077:raise ValueError('Publisher configuration must remain private')
  spec=json.loads(config.read_text());entry=next(e for e in spec['agents'] if e['id']==args.agent);token=spec['token'];session=entry['thread_id'];home=Path(spec.get('codex_home',str(Path.home()/'.codex')))
  sys.path.insert(0,str(Path.home()/'Library/Application Support/VFactory/python'));sys.path.insert(0,'/Users/jay/Dots')
 else:
  root=Path.home()/('.local/share/vmfactory-'+args.agent);spec=json.loads((root/'config.json').read_text());token=(root/'publisher.token').read_text().strip();session=spec['nativeSessionId'];home=Path.home()/'.codex';sys.path.insert(0,str(Path.home()/'Dots'))
 from cli.local_codex import DaemonRPC
 message=args.message
 if message=='latest':
  with DaemonRPC(home).connection() as call:
   rows=call('thread/items/list',{'threadId':session,'limit':100,'sortDirection':'desc'}).get('data',[])
  requests=[r for r in rows if (r.get('item',{}).get('clientId') or r.get('item',{}).get('id','')).lower()==request]
  if not requests:raise ValueError('Original request not in latest native page; use explicit published message ID')
  after=requests[0].get('startedAtMs',0)
  messages=[r for r in rows if r.get('item',{}).get('type')=='agentMessage' and r.get('startedAtMs',0)>=after]
  if not messages:raise ValueError('Write the actual outcome in chat first')
  message=max(messages,key=lambda r:r.get('startedAtMs',0))['item']['id']
 body={'agentId':args.agent,'nativeSessionId':session,'requestId':request,'stage':args.stage,'summary':args.summary,'messageId':message}
 if args.members:body['members']=args.members
 data=json.dumps(body).encode()
 for attempt in range(4):
  req=urllib.request.Request('https://dots.kosmos.institute/v1/vmfactory/notifications/milestones',data=data,headers={'Authorization':'Bearer '+token,'Content-Type':'application/json'},method='POST')
  try:
   with urllib.request.urlopen(req,timeout=15) as response:r=json.load(response)
   print(json.dumps({'saved':r['saved'],'created':r['created'],'eventId':r['record']['eventId'],'stage':r['record']['stage']}));return
  except urllib.error.HTTPError as error:
   if error.code==409 and attempt<3:time.sleep(2);continue
   raise RuntimeError('Milestone not accepted (HTTP '+str(error.code)+'); no success claimed') from None
if __name__=='__main__':
 try:main()
 except Exception as error:print(str(error),file=sys.stderr);sys.exit(1)
