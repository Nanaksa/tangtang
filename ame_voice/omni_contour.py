"""Keep the auditioned Japanese attack and release. Do not alter syllable lengths."""
import numpy as np
import prosody
from scipy import ndimage as nd
from scipy.interpolate import PchipInterpolator
sr=24000
def retune(x,pts,factor=1):
 n=len(x)
 ts,semi=np.transpose(pts)
 curve=PchipInterpolator(ts,semi)
 F=prosody.pitch_track(x)
 # Period-doubled frames: detect two similar periods only when supported by data.
 for idx in np.where(F<148)[0]:
  y=x[idx*240:idx*240+960];l=int(np.rint(sr/(2*F[idx])))
  if 2*np.dot(y[l:],y[:-l])>.40*(np.dot(y[l:],y[l:])+np.dot(y[:-l],y[:-l])):F[idx]*=2
 mask=nd.binary_closing(np.isfinite(F),np.ones(2))
 edges=np.diff(np.pad(mask.astype(int),1))
 out=x.copy()
 for i,j in zip(np.where(edges==1)[0],np.where(edges==-1)[0]):
  if j-i<4:continue
  a=int((i+1.75)*240); b=int((j+1.25)*240)
  if a<500 or b>n-500:continue
  fv=F[i:j];ok=np.isfinite(fv)
  freq=np.exp(nd.gaussian_filter1d(nd.median_filter(np.log(np.interp(np.arange(j-i),np.where(ok)[0],fv[ok])),size=3),.7))
  def period(at):return sr/np.interp(at/240-2-i,np.arange(j-i),freq)
  def ratio(at):return 2**(factor*curve(np.clip(at/sr,ts[0],ts[-1]))/12)
  if abs(ratio((a+b)/2)-1)<.004 and abs(ratio(a)-1)+abs(ratio(b)-1)<.013:continue
  anchor=np.argmax(abs(x[a:b]))+a
  marks=[anchor]
  for direction in (-1,1):
   m=anchor
   while (m>=a-200 if direction<0 else m<b+200):
    T=period(m); t0=int(np.rint(T))
    half=int(.68*T);ref=x[m-half:m+half+1]
    if m-3*t0<0 or m+3*t0>=n:break
    lo=max(1,int(.83*T));hi=int(1.18*T)
    ds=np.arange(lo,hi+1) if direction>0 else np.arange(-hi,-lo+1)
    zs=np.lib.stride_tricks.sliding_window_view(x[m+ds[0]-half:m+ds[-1]+half+1],len(ref))
    score=(2*(zs@ref))/(1e-11+np.dot(ref,ref)+np.sum(zs*zs,axis=1))-2.8*(abs(ds)/T-1)**2
    v=np.argmax(score)
    dist=ds[v]
    if score[v]<.32:dist=direction*t0
    m=m+dist;marks.append(m)
  ma=np.array(sorted(marks))
  if len(ma)<6:continue
  # Pitch-synchronous grains. Adjust spacing, preserve local waveform and timing.
  y=np.zeros(b-a); weights=np.zeros(b-a)
  outmark=float(ma[1])
  mids=(ma[1:]+ma[:-1])*.5
  while outmark<ma[-2]:
   z=round(outmark)
   g=np.clip(np.searchsorted(mids,outmark),1,len(ma)-2)
   base=ma[g];left=base-ma[g-1];right=ma[g+1]-base
   L=max(a-z,-left);R=min(b-z,right)
   if R>L:
    ix=np.arange(L,R);win=.5+.5*np.cos(np.pi*ix/np.where(ix<0,left,right))
    sl=slice(z+L-a,z+R-a)
    y[sl]+=win*x[base+L:base+R];weights[sl]+=win
   u=np.searchsorted(ma,outmark,side='right');T=ma[u]-ma[u-1]
   outmark+=T/ratio(outmark)
  blend=np.clip(np.minimum(np.arange(b-a),np.arange(b-a)[::-1])/min(190,(b-a)/4),0,1)
  blend=.5-.5*np.cos(np.pi*blend)
  y/=np.maximum(weights,.25)
  out[a:b]=blend*y+(1-blend)*x[a:b]
 return out

def fadeShape(x):
 f=prosody.pitch_track(x)
 inds=np.flatnonzero(np.isfinite(f))
 if len(inds)<12:return x
 val=f[inds];val[val<145]*=2
 left,right=(inds[[0,-1]]+2)/100
 attack=np.clip(12*np.log2(230/np.median(val[:17])),-2.2,0)
 ending=np.clip(12*np.log2(223/np.median(val[-16:])),0,1)
 poses=[[left,attack],[left+.18,attack*.87],[left+.45,0],[right-.45,0],[right-.19,ending*.72],[right,ending]]
 if right-left<1.1 or (attack==0 and ending==0):return x
 return retune(x,poses)
