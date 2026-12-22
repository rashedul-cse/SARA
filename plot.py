import pandas as pd, numpy as np, matplotlib as mpl
mpl.use("Agg")
import matplotlib.pyplot as plt
mpl.rcParams.update({'font.size':8,'pdf.fonttype':42,'axes.spines.top':False,'axes.spines.right':False})
s=pd.read_csv('supplementary_summary_ci.csv')
o=pd.read_csv('per_cluster_rollback_summary.csv')
fig,axs=plt.subplots(2,1,figsize=(3.55,3.9),layout='constrained')
for i,ax in enumerate(axs):
 labels=['7 days','30 days','90 days'] if i==0 else ['1 month','3 months','6 months']
 ax.set_title(['(a)  Synthetic rollback','(b)  Operate First rollback'][i],loc='left',fontsize=9,fontweight='bold')
 for j,k in enumerate(['naive_update','final_only_update','sara_update']):
  vals=[s.loc[(s.population=='planned rollback, synthetic') & (s.metric=='universal_unsafe') & (s.setting==g) & (s.strategy==k),'mean_pct'].iloc[0] for g in labels] if not i else (100*o[o.strategy==k].univ_unsafe).to_list()
  x=np.arange(3)+.26*(j-1)
  ax.bar(x,vals,.24,label=['All writes','Greedy','SARA'][j],color=['#424953','#bb6518','#1b5e9c'][j])
  for a,b in zip(x,vals):ax.text(a,b+(.15 if i else 1.4),f'{b:.1f}' if 0<b<100 else f'{b:g}',ha='center',fontsize=7)
 ax.set_xticks(range(3),labels);ax.set_ylim(0,13.8 if i else 119);ax.set_ylabel('Unsafe plans (%)');ax.set_axisbelow(True);ax.grid(axis='y',lw=.35,color='0.83')
axs[1].legend(loc='upper left',frameon=False,fontsize=7)
fig.savefig('fig_overwrite.pdf')
