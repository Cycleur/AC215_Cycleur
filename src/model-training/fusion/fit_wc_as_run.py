# Follows "多任务模型流程计划" (Dec 1, 2026): offset-only rater adjustment, F = w*S + (1-w)*A + c,
# w by 5-fold spatial CV (Spearman), 1-SE tie rule -> closest to default, c = mean bias; nested CV for honest estimate.
import json, numpy as np, pandas as pd, pickle
from scipy.stats import spearmanr
W=['hongyuyue_30','xiaozaowang_60','Jiang_30','Liufei_30']
ds=pd.read_parquet('mr/dataset.parquet').set_index('h3_index')
F={w:json.load(open(f'final4/{w}.json')) for w in W}
PK=pickle.load(open('mr/preds_all.pkl','rb')); EX=pickle.load(open('mr/preds_extra.pkl','rb'))
WEIGHTS=PK['WEIGHTS']; DIMS=list(WEIGHTS)+['visual_clutter']
z=lambda x: (x-1)/4
# ---- 3. human standardisation: 0-1, offset per rater x dim from the overlap (anchors), merge
anc=F[W[0]]['anchors']
def sc(w,c,k):
    v=F[w]['records'][c]['scores'].get(k); return z(v) if v else np.nan
A_=np.array([[[sc(w,c,k) for k in DIMS] for c in anc] for w in W])          # rater x cell x dim
gm=np.nanmean(A_,0); off=np.nanmean(A_-gm[None],1)                           # rater x dim
rows=[]
for c_i,c in enumerate(anc):
    v=A_[:,c_i,:]-off; rows.append(dict(h3=c,grp='n1',sv=bool(F[W[0]]['cells'][c]['has_streetview']),**{k:(np.nanmean(v[:,j]) if np.sum(~np.isnan(v[:,j]))>=2 else np.nan) for j,k in enumerate(DIMS)}))
for wi,w in enumerate(W):
    for c in F[w]['individual']:
        rows.append(dict(h3=c,grp='n2',sv=bool(F[w]['cells'][c]['has_streetview']),**{k:sc(w,c,k)-off[wi,j] for j,k in enumerate(DIMS)}))
H=pd.DataFrame(rows); H['region']=ds.loc[H.h3,'region'].values; H['block']=ds.loc[H.h3,'block_id'].values
print('rater offsets (0-1 scale), max |off| per rater:',{w:round(float(np.nanmax(np.abs(off[i]))),3) for i,w in enumerate(W)})
# ---- model predictions on 0-1 scale (raw heads, no street->aerial mapping)
A=z(PK['A_raw']).reindex(H.h3); S=z(PK['S_raw']).reindex(H.h3); A['visual_clutter']=np.nan
CTRL={'Aerial-only':A.copy(),'Online(old)':z(EX['Old']).reindex(H.h3),'R':z(PK['schemes']['R']).reindex(H.h3),
      'Gemini-aerial':pd.DataFrame({k:ds.loc[H.h3,f'aerial__{k}'].values if f'aerial__{k}' in ds else np.nan for k in DIMS},index=H.h3),
      'Gemini-fused':pd.DataFrame({k:ds.loc[H.h3,k].values for k in DIMS},index=H.h3)}
CTRL['Aerial-only']['visual_clutter']=np.nan
# special dims: humans almost all give 1
raw1={k:float(np.mean([F[w]['records'][c]['scores'].get(k)==1 for w in W for c in F[w]['individual']+anc if F[w]['records'][c]['scores'].get(k)])) for k in DIMS}
SPECIAL=[k for k in DIMS if raw1[k]>=0.90 and k!='visual_clutter']
print('share of human scores = 1:',{k[:10]:round(v,2) for k,v in raw1.items()}); print('special (>=90% ones): w=default, c only ->',SPECIAL)
# spatial folds: whole blocks to folds
rng=np.random.default_rng(42); ub=np.array(sorted(H.block.unique())); rng.shuffle(ub); bf={b:i%5 for i,b in enumerate(ub)}; H['fold']=H.block.map(bf).values
GRID=np.round(np.arange(0,1.01,0.1),1)
def sp(a,b):
    ok=~np.isnan(a)&~np.isnan(b); return spearmanr(a[ok],b[ok])[0] if ok.sum()>5 and np.std(a[ok])>0 and np.std(b[ok])>0 else np.nan
def pick_w(tr,k,default):
    """tr: boolean mask of training cells. Returns chosen w per plan."""
    if k=='visual_clutter': return 1.0
    if k in SPECIAL: return default
    m=tr&H.sv.values; folds=[f for f in np.unique(H.fold[m])]
    h=H[k].values; a=A[k].values; s=S[k].values
    R=np.array([[sp((w*s+(1-w)*a)[m&(H.fold.values==f)],h[m&(H.fold.values==f)]) for f in folds] for w in GRID])  # grid x folds
    mean=np.nanmean(R,1); b=int(np.nanargmax(mean)); se=np.nanstd(R[b])/np.sqrt(len(folds))
    cand=[i for i in range(len(GRID)) if mean[i]>=mean[b]-se]
    return float(GRID[min(cand,key=lambda i:(abs(GRID[i]-default),-mean[i]))])
def fit(tr,default_of):
    P={}
    for k in DIMS:
        w=pick_w(tr,k,default_of(k)); s=S[k].values; a=A[k].values; h=H[k].values
        m=tr&H.sv.values; mix=s if w==1 else w*s+(1-w)*a; c=np.nanmean((h-mix)[m])
        ca=np.nanmean((h-a)[tr]) if k!='visual_clutter' else np.nan
        P[k]=dict(w=w,c=float(c),c_aerial=float(ca) if not np.isnan(ca) else None)
    return P
def apply(P,idx):
    out=pd.DataFrame(index=H.h3[idx])
    for k in DIMS:
        w,c,ca=P[k]['w'],P[k]['c'],P[k]['c_aerial']; s=S[k].values[idx]; a=A[k].values[idx]; sv=H.sv.values[idx]
        mix=(s if w==1 else w*s+(1-w)*a)+c
        noview=(a+ca) if ca is not None else np.full(len(a),np.nan)   # no street view -> aerial only (clutter: none)
        out[k]=np.clip(np.where(sv,mix,noview),0,1)
    return out.values
DEFAULTS={'default 0.5':lambda k:0.5,'default = current weights':lambda k:WEIGHTS.get(k,1.0)}
# ---- nested CV: honest out-of-fold estimate of the whole procedure (n3 not rated yet)
res={}
for dn,dfn in DEFAULTS.items():
    oof=np.full((len(H),len(DIMS)),np.nan); chosen=[]
    for f in range(5):
        te=(H.fold.values==f); tr=~te
        P=fit(tr,dfn); chosen.append({k:P[k]['w'] for k in DIMS}); oof[te]=apply(P,te)
    res['Plan mix ('+dn+')']=oof
    print(f'\n[{dn}] w chosen in each outer fold:'); print(pd.DataFrame(chosen,index=[f'f{i}' for i in range(5)]).T.to_string())
# controls: same c calibration (c fit on training folds)
for n,M in CTRL.items():
    oof=np.full((len(H),len(DIMS)),np.nan); X=M[DIMS].values.astype(float)
    for f in range(5):
        te=(H.fold.values==f); tr=~te
        c=np.nanmean(H[DIMS].values[tr]-X[tr],0); oof[te]=np.clip(X[te]+c,0,1)
    res[n]=oof
pickle.dump({'H':H,'res':res,'DIMS':DIMS,'SPECIAL':SPECIAL},open('plan_oof.pkl','wb'))
# final sealed parameters (fit on all n1+n2) for both defaults
seal={dn:fit(np.ones(len(H),bool),dfn) for dn,dfn in DEFAULTS.items()}
json.dump({'plan':'多任务模型流程计划 2026-12-01','fit_on':'n1 (60 anchors, 4-rater mean) + n2 (560 individual)','scale':'0-1','rater_offsets':{w:dict(zip(DIMS,map(float,off[i]))) for i,w in enumerate(W)},'special_dims':SPECIAL,'params':seal},open('plan_wc.json','w'),ensure_ascii=False,indent=1)
print('\nsealed w (fit on all):'); print(pd.DataFrame({dn:{k:v['w'] for k,v in P.items()} for dn,P in seal.items()}).to_string())
