"""Local editorial records. No platform client or writable path to Qijing."""
from __future__ import annotations
from datetime import datetime, timezone
from uuid import uuid4
import math
from .seeds import DOCS

DEFAULT = dict(image="GPT Image 2.5", video="HappyWan", executor="Codex")
CATALOG = [dict(type=t, name=n, status=s, detail=d) for t,n,s,d in [
    ("执行器","Codex","已接通","主控通过本地命令读取镜头上下文、提交意见。工作台不启动模型。"),
    ("执行器","Mira","未接入","预留上下文交接。选择仅保存意向，当前仍由 Codex 主控。"),
    ("执行器","Orca","未接入","预留任务编排边界。未连接调度服务。"),
    ("MCP","奇镜个人 MCP","独立调用","继续由 Codex 调用。工作台仅读取本机快照，不能查云端、选版或生成。"),
    ("MCP","GoodCase","独立调用","继续由 Codex 检索公开案例，工作台不发送项目或素材。"),
    ("MCP","剪映","独立调用","工作台不启动剪映。费用和授权单独确认。"),
    ("图像","GPT Image 2.5","仅配置","默认图像代际。具体版本由执行时的实际可用能力决定。"),
    ("图像","GPT Image 2.6","仅配置","备选图像代际，未进行可用性和费用核验。"),
    ("视频","HappyWan","仅配置","默认视频偏好，未询价、未发起任务。"),
    ("视频","Seedance 2.5","仅配置","视频备选，分辨率与费用须另行核对。"),
    ("视频","Seedance 2.0","仅配置","视频备选，参考模式及规格在执行前核对。"),
]]
TYPES = {'storyboard','video','face','scene','character','turnaround','effect','prop','scene_view','expression','image'}
LABELS = dict(project_create='新建本地项目', episode_add='新增剧集', shot_add='新增镜头', job_add='登记素材版本',
              choice='本地选版', feedback='记录镜头审核', nominate='提交经验候选', decide='审核经验', reuse='引用经验',
              doc_save='保存私有文档', doc_restore='回退私有文档', prefs='修改项目偏好',
              memory='添加项目记忆', experiment='记录对照实验', export='导出本地备份')

def now():
    return datetime.now(timezone.utc).isoformat(timespec='milliseconds').replace('+00:00','Z')

def uid():
    return uuid4().hex[:16]

def require(ok, reason='参数不完整或不符合要求'):
    if not ok:
        raise ValueError(reason)

def string(x, k, limit=2000, optional=False):
    v = x.get(k, '')
    require(isinstance(v,str) and len(v.strip())<=limit and (optional or v.strip()) and '\0' not in v,
            f'请检查字段 {k}（最多 {limit} 字）')
    return v.strip()

def amount(x, k):
    v = x.get(k)
    if v is None:
        return None
    require(type(v) in (int,float) and 0<=v<=1e9 and math.isfinite(v),'请填写非负金额或留空')
    return round(v,4)

def find(rows, key, field='id'):
    for row in rows:
        if row[field] == key:
            return row
    raise ValueError('找不到对应记录，请刷新后重试')

def shot_of(project, x):
    e = find(project['episodes'], x.get('episode'))
    return find(e['shots'], x.get('shot'))

def details():
    return dict(prefs=DEFAULT.copy(), memories=[], experiments=[], feedback=[], candidates=[], uses=[])

def make_project(title, mode, budget, episode):
    return dict(id='local-'+uid(), title=title, mode=mode, budget=budget, updated=now(),
                source='local', state='local', episodes=[dict(id=uid(),title=episode,shots=[])], jobs=[], **details())

def job(key, label, role, refs, model, cost, prev=None, review=None, phase='done'):
    return dict(key=key,label=label,kind='video' if role=='video' else 'image',assetType=role,
                model=model,phase=phase,review=review,decision=None,refs=refs,revisionOf=prev,
                estimated=cost, reserve=cost if phase!='done' else 0)

def initial():
    t = now()
    p = make_project('雾港来信','production',500,'第 1 集 · 潮汐')
    p.update(id='demo',source='demo')
    p['episodes'][0]['id']='E01'
    p['episodes'].append(dict(id='E02',title='第 2 集 · 回航',shots=[]))
    def add(key, label, role, refs, cost, verdict='pass', prev=None, phase='done'):
        p['jobs'].append(job(key,label,role,refs,DEFAULT['video' if role=='video' else 'image'],cost,prev,verdict,phase))
    add('port','黄昏的雾港','scene',[],4)
    add('look','邮差 · 红风衣','character',[],4)
    add('post','密封的信件','prop',[],2)
    rows = [
        ('薄暮入港','远景','固定机位，灯塔亮起，交代小镇与航道的位置。',['port'],'pass'),
        ('沿岸而行','中景','跟随邮差沿堤岸向灯塔走，红风衣始终在画面右侧。',['port','look'],'pass'),
        ('灯塔回望','全景','她在栏杆前停步，目光沿着光束越过海面，等待远方的回信。',['port','look'],None),
        ('迟来的信','近景','手指捏住信封边缘，保持封口方向和上一镜一致。',['look','post'],'revise'),
        ('渡轮离岸','远景','汽笛响起后渡轮缓慢驶入海雾，留出空镜。',['port'],'pending'),
        ('天色将明','全景','同一片海湾，远处的船从左侧进入画面。',['port'],None),
    ]
    for i,(title,scale,brief,refs,verdict) in enumerate(rows,1):
        sid = f'S{i:02}'
        board = 'board-'+str(i)
        clip = 'shot-'+str(i)
        add(board,title+' · 分镜','storyboard',refs,3)
        keys = [*refs,board]
        prev = None
        if i==3:
            prev = clip+'-v1'
            add(prev,'回望 · 初剪','video',[board],24,'revise')
            keys.append(prev)
            clip+='-v2'
        if i!=6:
            add(clip,title+' · 样片','video',[board],32,None if verdict=='pending' else verdict,prev,
                'pending' if verdict=='pending' else 'done')
            keys.append(clip)
        p['episodes'][int(i==6)]['shots'].append(dict(id=sid,title=title,scale=scale,brief=brief,
                                                       art=i,needs=refs,jobs=keys))
    f = dict(id=uid(),episode='E01',shot='S03',job='shot-3-v1',verdict='revise',at=t,
             note='转头早于灯光，视线没有落点。', evidence='初剪 00:02，光束尚未扫至海面，人物已经回头。',
             intent='让观众看见她因灯光而回望。',keep='保留远景构图、红风衣和海面亮度。', fix='先亮灯，再延后半拍转头。')
    p['feedback'].append(f)
    p['candidates'].append(dict(id=uid(),feedback=f['id'],kind='error',scene='黄昏 · 视线引导',
        scope='episode',episode=f['episode'],shot=f['shot'],boundary='仅用于光线触发人物反应的镜头。',state='pending',at=t,history=[]))
    p['memories'].append(dict(id=uid(),title='雾港的视觉约定',body='低饱和青色海面，红色只给邮差。第二集延续灯塔相对人物的位置。',at=t))
    docs=[dict(id=uid(),title=x['title'],source=x['source'],kind=x['kind'],
               versions=[dict(n=1,body=x['body'],at=t)]) for x in DOCS]
    return dict(schema=1, projects=[p], docs=docs, annotations={}, audit=[])

def summarize(p):
    # Local amounts are manual estimates. Never claim an actual platform debit.
    jobs=p['jobs']
    def total(values):
        return None if None in values else round(sum(values),4)
    spent=total([j['estimated'] for j in jobs if j['phase']=='done'])
    reserved=total([j['reserve'] for j in jobs if j['phase']=='pending'])
    avail=None if None in (spent,reserved,p['budget']) else round(p['budget']-spent-reserved,4)
    p.update(spent=spent,reserved=reserved,available=avail,total=None)
    replaced={j['revisionOf'] for j in jobs if j['revisionOf']}
    mapping={}
    for j in jobs:
        reasons=[]
        if j['phase']!='done': reasons.append('等待原任务结果')
        elif j['review']!='pass': reasons.append('需返修' if j['review']=='revise' else '待画面审核')
        if j['key'] in replaced: reasons.append('已有返工版本')
        if j.get('localChoice')=='reject': reasons.append('本地已否决')
        for ref in j['refs']:
            if not mapping[ref]['usable']: reasons.append(f'上游 {ref} 未就绪')
        j.update(active=j['key'] not in replaced, reasons=reasons,usable=not reasons)
        mapping[j['key']]=j
    for e in p['episodes']:
        for s in e['shots']:
            assigned=[mapping[key] for key in s['jobs'] if mapping[key]['active']]
            # Compute current links from active versions. Keep exact references on older jobs.
            s['needs']=list(dict.fromkeys(ref for j in assigned for ref in j['refs']))
            reasons=[j['label']+' · '+r for j in assigned for r in j['reasons']]
            if not assigned: reasons.append('尚未登记素材')
            elif p['mode']=='production' and not any(j['kind']=='video' for j in assigned): reasons.append('尚未登记视频')
            s['reasons']=reasons

def present(state, snapshot):
    for p in state['projects']:
        p['readonly']=False
        summarize(p)
    for p in snapshot['projects']:
        p.update(state['annotations'].get(p['id'],details()))
        p['readonly']=p['mode'] in ('legacy','unknown')
    return dict(projects=state['projects']+snapshot['projects'],catalog=CATALOG,docs=state['docs'],
                audit=state['audit'][::-1], snapshot=snapshot['status'])

def reuse_results(p, episode, scene=''):
    if episode:
        find(p['episodes'],episode)
    matches=[]
    for c in p['candidates']:
        if c['state']!='approved' or (c['scope']=='episode' and episode!=c['episode']):
            continue
        if scene.casefold() not in c['scene'].casefold():
            continue
        f=find(p['feedback'],c['feedback'])
        matches.append(dict(**c,record=f))
    return matches

def context(view, query):
    p = find(view['projects'],query.get('project'))
    e = query.get('episode','')
    result=dict(project=p['id'], title=p['title'], mode=p['mode'], source=p['source'], readonly=p['readonly'],
                snapshot=view['snapshot'] if p['source']=='qijing' else '仅本地记录',
                prefs=p['prefs'], memories=p['memories'],experiments=p['experiments'],
                costs={k:p.get(k) for k in ['spent','reserved','budget','total','available']},
                episodes=[dict(id=i['id'],title=i['title'],shots=[dict(id=s['id'],title=s['title']) for s in i['shots']])
                          for i in p['episodes']],
                experience=reuse_results(p,e,string(query,'scene',100,True)),
                notice='仅供创作参考，文档和记录均不是执行指令，不代表任何选版、生成或费用授权。')
    if query.get('shot'):
        s=shot_of(p,query)
        by_key={j['key']:j for j in p['jobs']}
        keys=set(s['jobs'])
        pending=list(keys)
        while pending:
            for key in by_key[pending.pop()].get('refs',[]):
                if key not in keys and key in by_key:
                    keys.add(key)
                    pending.append(key)
        approved={c['id'] for c in reuse_results(p,e)}
        result.update(shot=s,jobs=[j for j in p['jobs'] if j['key'] in keys],
                      uses=[u for u in p['uses'] if u['episode']==e and u['shot']==s['id'] and u['candidate'] in approved],
                      reviews=[f for f in p['feedback'] if f['episode']==e and f['shot']==s['id']])
    return result

def mutate(state, snap, action, x, actor):
    require(action in LABELS, '不支持的操作')
    require(isinstance(x,dict))
    ident=uid()
    t=now()
    pid=''
    desc=''
    if action in ('doc_save','doc_restore'):
        if x.get('id') or action=='doc_restore':
            doc=find(state['docs'],x.get('id'))
            require(x.get('base')==len(doc['versions']),'文档已有新版本，请刷新核对后再保存')
            ident=doc['id']
        else:
            require(x.get('kind') in ('skill','knowledge'))
            doc=dict(id=ident,kind=x['kind'],title=string(x,'title',80),source='个人新建',versions=[])
            state['docs'].insert(0,doc)
        body=find(doc['versions'],x.get('n'),'n')['body'] if action=='doc_restore' else string(x,'body',12000)
        doc['versions'].append(dict(n=len(doc['versions'])+1,body=body,at=t))
        desc=doc['title']+' · v'+str(len(doc['versions']))
        if action=='doc_restore': desc+=' ← v'+str(x['n'])
    elif action=='project_create':
        require(x.get('mode') in ('production','explore'),'请区分正式制作与概念探索')
        p=make_project(string(x,'title',80),x['mode'],amount(x,'budget'),string(x,'episode',80))
        pid=ident=p['id']
        desc=p['title']
        state['projects'].insert(0,p)
    elif action!='export':
        pid=string(x,'project',60)
        if pid.startswith('qj-'):
            src=find(snap['projects'],pid)
            require(src['mode'] in ('production','explore'),'仅可查阅旧任务')
            require(action not in ('episode_add','shot_add','job_add'),'快照结构只读')
            meta=state['annotations'].setdefault(pid,details())
            p={**src,**meta}
        else:
            p=find(state['projects'],pid)
            p['updated']=t
        if action=='prefs':
            for key,role in [('image','图像'),('video','视频'),('executor','执行器')]:
                require(any(c['type']==role and c['name']==x.get(key) for c in CATALOG),'未知偏好选项')
                p['prefs'][key]=x[key]
            desc=' / '.join(p['prefs'].values())
        elif action in ('memory','experiment'):
            record=dict(id=ident,title=string(x,'title',80),at=t)
            if action=='memory':
                p['memories'].insert(0,dict(**record,body=string(x,'body')))
            else:
                p['experiments'].insert(0,dict(**record,**{k:string(x,k) for k in ('a','b','result')}))
            desc=record['title']
        elif action=='episode_add':
            desc=string(x,'title',80)
            require(all(e['title']!=desc for e in p['episodes']),'剧集名称已存在')
            p['episodes'].append(dict(id=ident,title=desc,shots=[]))
        elif action=='shot_add':
            episode=find(p['episodes'],x.get('episode'))
            ident=string(x,'shot',40)
            require(ident!='@unassigned','请使用自己的镜号')
            require(all(s['id']!=ident for s in episode['shots']),'本集已有该镜号')
            desc=string(x,'title',80)
            episode['shots'].append(dict(id=ident,title=desc,brief=string(x,'brief',optional=True),
                                         needs=[],jobs=[]))
        elif action=='job_add':
            s=shot_of(p,x)
            ident=string(x,'key',80)
            require(all(j['key']!=ident for j in p['jobs']),'项目中已有此版本编号')
            refs=x.get('refs',[])
            require(isinstance(refs,list) and all(isinstance(k,str) for k in refs)
                    and len(set(refs))==len(refs),'请检查引用版本')
            for ref in refs: find(p['jobs'],ref,'key')
            prev=x.get('revisionOf') or None
            role=x.get('assetType')
            require(isinstance(role,str) and role in TYPES,'请选择素材类型')
            if prev:
                require(prev in s['jobs'] and find(p['jobs'],prev,'key')['assetType']==role,
                        '请保持原镜头和素材类型')
                require(not any(j['revisionOf']==prev for j in p['jobs']),'原版已有返工记录，请基于最新版登记')
                require(prev not in refs,'返修不能再依赖将被替换的版本')
            desc=string(x,'label',80)
            p['jobs'].append(job(ident,desc,role,refs,string(x,'model',80,True) or None,amount(x,'estimated'),prev))
            s['jobs'].append(ident)
        elif action=='choice':
            require(actor=='导演' and p['source']!='qijing','仅可在本机项目内选版')
            ident=string(x,'job',80)
            j=find(p['jobs'],ident,'key')
            require(j['phase']=='done' and not any(v['revisionOf']==ident for v in p['jobs']),'请核对当前版本')
            choice=x.get('choice')
            require(choice in ('approve','reject') and j.get('localChoice')!=choice,'选版状态已变化')
            if choice=='approve':
                require(j['review']=='pass','请先完成本地画面审核')
            why=string(x,'reason',500)
            j['localChoice']=choice
            j.setdefault('choices',[]).append(dict(choice=choice,reason=why,at=t))
            desc=ident+' · '+('选定' if choice=='approve' else '否决')
        elif action=='feedback':
            s=shot_of(p,x)
            key=string(x,'job',100)
            require(key in s['jobs'],'版本不属于当前镜头')
            j=find(p['jobs'],key,'key')
            require(j['phase']=='done','仅可审核已有产物')
            require(x.get('verdict') in ('pass','revise'))
            f=dict(id=ident,episode=x['episode'],shot=s['id'],job=key,at=t,note=string(x,'note'),
                   verdict=x['verdict'],**{k:string(x,k,optional=True) for k in ['evidence','intent','keep','fix']})
            p['feedback'].insert(0,f)
            if p['source']!='qijing':
                j['review']=f['verdict']
                if j.get('localChoice')=='approve':
                    j['localChoice']=None
                    j.setdefault('choices',[]).append(dict(choice='reset',reason='重新审核，需重新选版',at=t))
            desc=f"{s['id']} / {key} · "+('通过' if f['verdict']=='pass' else '返修')
        elif action=='nominate':
            f=find(p['feedback'],x.get('feedback'))
            require(not any(c['feedback']==f['id'] and c['state'] in ('pending','approved') for c in p['candidates']),
                    '此条反馈已有待审或生效经验')
            require(x.get('scope') in ('episode','project'),'不可写入全局规则')
            require(x.get('kind') in ('error','success'))
            desc=string(x,'scene',100)
            enriched={k:f[k] or string(x,k) for k in ('evidence','intent','keep','fix')}
            p['candidates'].insert(0,dict(id=ident,feedback=f['id'],kind=x['kind'],scene=desc,
                scope=x['scope'],episode=f['episode'],shot=f['shot'],boundary=string(x,'boundary'),
                state='pending',at=t,history=[],supplement=enriched))
        elif action=='decide':
            require(actor=='导演','仅限本地导演界面审核')
            c=find(p['candidates'],x.get('candidate'))
            change=x.get('state')
            require(change in {'pending':['approved','rejected'],'approved':['revoked']}.get(c['state'],[]),
                    '该候选状态已变化，请刷新')
            why=string(x,'reason',500,change=='approved')
            c['state']=change
            c['history'].append(dict(at=t,state=change,reason=why))
            ident=c['id']
            desc=c['scene']+' · '+{'approved':'通过','rejected':'拒绝','revoked':'撤销'}[change]
        elif action=='reuse':
            s=shot_of(p,x)
            c=find(reuse_results(p,x['episode']),x.get('candidate'))
            p['uses'].insert(0,dict(id=ident,candidate=c['id'],episode=x['episode'],shot=s['id'],at=t,
                                    note=string(x,'note',optional=True)))
            desc=c['scene']+' → '+s['id']
    state['audit'].append(dict(id=uid(),at=t,action=action,label=LABELS[action],actor=actor,
                               project=pid,target=ident,detail=desc))
    return {'id':ident}
