# ruff: noqa: F821
# Runs the first part of fit_wc_as_run.py (data, folds, helpers; everything before the nested CV) with its prints silenced,
# so H, A, S, DIMS, GRID and sp come from there. During the run the fit script was called plan_mix.py.
import numpy as np, pandas as pd, pickle
exec(open('fit_wc_as_run.py').read().split("# ---- nested CV")[0].replace("print(","(lambda *a,**k:None)("))
# CV curve (all n1+n2 street-view cells), mean Spearman over 5 folds
print('CV Spearman by w (street-view cells, all data):')
m=H.sv.values; rows={}
for k in DIMS:
    if k=='visual_clutter': continue
    h=H[k].values; a=A[k].values; s=S[k].values
    Rm=np.array([[sp((w*s+(1-w)*a)[m&(H.fold.values==f)],h[m&(H.fold.values==f)]) for f in range(5)] for w in GRID])
    rows[k[:12]]=np.nanmean(Rm,1).round(3).tolist()+[round(float(np.nanstd(Rm[np.nanargmax(np.nanmean(Rm,1))])/np.sqrt(5)),3)]
print(pd.DataFrame(rows,index=[f'w={w}' for w in GRID]+['1SE']).T.to_string())
D=pickle.load(open('plan_oof.pkl','rb')); res=D['res']; Hh=D['H']; Y=Hh[DIMS].values.astype(float)
D14=[j for j,k in enumerate(DIMS) if k!='farmland_pastoral']; D13=[j for j in D14 if DIMS[j]!='visual_clutter']
def metrics(P,idx,cols):
    mae=np.nanmean(np.abs(P[idx][:,cols]-Y[idx][:,cols])); rho=np.nanmean([sp(P[idx][:,j],Y[idx][:,j]) for j in cols]); return mae,rho
names=list(res)
print('\nOut-of-fold on n1+n2 (620 cells), 0-1 scale. MAE lower better, Spearman higher better')
allidx=np.arange(len(Hh))
for cols,lab in [(D14,'14 dims (no farmland)'),(D13,'13 dims (no farmland, no clutter)')]:
    print(' ',lab)
    for n in names:
        if lab.startswith('14') and n in ('Aerial-only','Gemini-aerial'): continue
        mae,rho=metrics(res[n],allidx,cols); print(f'    {n:34s} MAE {mae:.4f}  Spearman {rho:.3f}')
# block bootstrap of differences: plan mix (default=current) vs others
blocks=Hh.block.values; ub=np.unique(blocks); bid={b:np.where(blocks==b)[0] for b in ub}; rng=np.random.default_rng(9)
Sm=[np.concatenate([bid[b] for b in rng.choice(ub,len(ub))]) for _ in range(1000)]
P0='Plan mix (default = current weights)'
print(f'\n{P0} minus control (95% block-bootstrap CI). MAE: negative = plan better; Spearman: positive = plan better')
for n in names:
    if n==P0: continue
    cols=D13 if n in ('Aerial-only','Gemini-aerial') else D14
    dm=[];dr=[]
    for i in Sm:
        a=metrics(res[P0],i,cols); b=metrics(res[n],i,cols); dm.append(a[0]-b[0]); dr.append(a[1]-b[1])
    dm=np.array(dm); dr=np.array(dr); b0=metrics(res[P0],allidx,cols); b1=metrics(res[n],allidx,cols)
    print(f'  vs {n:34s} ({len(cols)}d) MAE {b0[0]-b1[0]:+.4f} [{np.percentile(dm,2.5):+.4f},{np.percentile(dm,97.5):+.4f}]   Spearman {b0[1]-b1[1]:+.3f} [{np.percentile(dr,2.5):+.3f},{np.percentile(dr,97.5):+.3f}]')
# launch threshold vs online model
on=res['Online(old)']; pl=res[P0]; j=lambda k: DIMS.index(k)
print('\nLaunch threshold check (vs online model):')
print('  tree_canopy MAE  plan %.4f  online %.4f'%(np.nanmean(np.abs(pl[:,j('tree_canopy')]-Y[:,j('tree_canopy')])),np.nanmean(np.abs(on[:,j('tree_canopy')]-Y[:,j('tree_canopy')]))))
for k in ['architectural_character','historic_character','commercial_district']:
    print(f'  {k:24s} Spearman plan {sp(pl[:,j(k)],Y[:,j(k)]):.3f}  online {sp(on[:,j(k)],Y[:,j(k)]):.3f}')
print('  overall MAE (14d) plan %.4f online %.4f  (allowed worse by <=0.005)'%(metrics(pl,allidx,D14)[0],metrics(on,allidx,D14)[0]))
print('\nper-dim (plan default=current | online | R | Gemini-fused): MAE / Spearman')
for jj in D14:
    print(f'  {DIMS[jj]:24s}'+'  '.join(f'{np.nanmean(np.abs(res[n][:,jj]-Y[:,jj])):.3f}/{sp(res[n][:,jj],Y[:,jj]):.2f}' for n in [P0,'Online(old)','R','Gemini-fused']))
