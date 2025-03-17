#!/usr/bin/env python
# -*- coding: utf-8 -*-
import argparse
import os
import sys
import pandas as pd
import numpy as np
import matplotlib as mpl
#import matplotlib
mpl.use('Agg')
import matplotlib.pyplot as plt
plt.style.use('ggplot')

#from scipy import sparse
#import matplotlib.gridspec as gridspec
from mpl_toolkits.axes_grid1.inset_locator import inset_axes
#import scipy
import scipy.cluster.hierarchy as sch
import scipy.spatial.distance as dist
#import copy
#import scipy.stats as ss
#from sklearn.preprocessing import StandardScaler
import matplotlib.gridspec as gridspec

import warnings
warnings.filterwarnings("ignore")

__author__ = 'Yuan Zan'
__mail__ = 'zanyuan@annoroad.com'
__date__ = '20171208'
__version__ = '0.0.1'


class MidpointNormalize(mpl.colors.Normalize):
    """
    Normalise the colorbar so that diverging bars work there way either side from a prescribed midpoint value)

    e.g. im=ax1.imshow(array, norm=MidpointNormalize(midpoint=0.,vmin=-100, vmax=100))
    """
    def __init__(self, vmin=None, vmax=None, midpoint=None, clip=False):
        self.midpoint = midpoint
        mpl.colors.Normalize.__init__(self, vmin, vmax, clip)

    def __call__(self, value, clip=None):
        # I'm ignoring masked values and all kinds of edge cases to make a
        # simple example...
        x, y = [self.vmin, self.midpoint, self.vmax], [0, 0.5, 1]
        return np.ma.masked_array(np.interp(value, x, y), np.isnan(value))

def plot_pcolormesh(ax,df,colors,sample1,sample2,chrom,start,end,binsize):
    title = '{0} minus {1}\n{2}:{3}-{4} binsize={5}'.format(sample1,sample2,chrom,start,end,binsize)
    if end == 0:
        title = '{0} minus {1}\n{2} binsize={5}'.format(sample1,sample2,chrom,start,end,binsize)
    #df = df.ix[start:end,start:end]
    df_pm = np.ravel(df)
    df_pm = df_pm[(df_pm != np.inf) & (df_pm != -np.inf)]
    pp = df_pm[df_pm>0]
    pm = df_pm[df_pm<0]

    pp75 = np.nanpercentile(pp, 85)
    pm75 = np.nanpercentile(pm, 15)
    #df[df>pp75] = pp75
    #df[df<pm75] = pm75

    my_cmap = plt.get_cmap(colors)
    my_cmap.set_bad('silver')

    im = ax.matshow(df, cmap=my_cmap, clim=(pm75, pp75), norm=MidpointNormalize(midpoint=0,vmin=pm75, vmax=pp75))
    ax.set_title(title)
    colorbar(ax,im,pp75,pm75,sample1,sample2)

def plot_contactmap(ax,df,colors,start,end,sample,chrom,binsize):
    title = '{0} {1}:{2}-{3}\nbinsize={4}'.format(sample,chrom,start,end,binsize)
    if end == 0:
        title = '{0}\n{1} binsize={4}'.format(sample,chrom,start,end,binsize)
    #df = df.ix[start:end,start:end]

    df_pm = np.ravel(np.log2(df))
    df_pm = df_pm[(df_pm != np.inf) & (df_pm != -np.inf)]
    pp = np.nanpercentile(df_pm, 90)
    pm = np.nanpercentile(df_pm, 20)
    #df[df>pp75] = pp75
    #df[df<pm75] = pm75
    my_cmap = plt.get_cmap(colors)
    my_cmap.set_bad('silver')
    im = ax.matshow(np.log2(df), cmap=my_cmap, clim=(pm, pp))
    ax.set_title(title)
    colorbar_contact_map(ax,im,pp,pm)

def pureheatmap(ax,start,end):
    for i in ['bottom','left','top','right']:
        ax.spines[i].set_color('black')
        ax.spines[i].set_linewidth(0.5)

    ax.tick_params(bottom ='on',top='off',left='on',right='off') #去掉tick线
    ax.xaxis.set_ticks_position('bottom')
    ax.yaxis.set_ticks_position('left')
    ax.set_xlim([start,end])
    ax.set_ylim([end,start])
    ax.grid(False)


def colorbar(axm,im,vmax,vmin,sample1,sample2):
    axins1 = inset_axes(axm, width="2%", height="50%", loc=2, bbox_to_anchor=(1, 0.2, 2.5, 0.5), bbox_transform=axm.transAxes,) 
    #vmin_all = min([abs(vmax),abs(vmin)])
    #ticks = [vmin_all*-0.9,vmin_all*-0.5, 0,vmax*0.5, vmax*0.9]
    ticks2 = [vmin,0,vmax]

    cbar=plt.colorbar(im, cax=axins1, orientation='vertical',ticks = ticks2)
    #cbar.ax.set_yticklabels(['{0}\nenriched\ninteractions'.format(sample2),0, '{0}\nenriched\ninteractions'.format(sample1)])
    cbar.ax.set_yticklabels(['{0}'.format(sample2),0, '{0}'.format(sample1)])

def colorbar_contact_map(axm,im,vmax,vmin):
    axins1 = inset_axes(axm, width="2%", height="50%", loc=2, bbox_to_anchor=(1, 0.2, 2.5, 0.5), bbox_transform=axm.transAxes,)
    un = (vmax-vmin)/100
    ticks = [float('%.2f' % i) for i in [vmin + un*10, vmax-un*10]]
    cbar=plt.colorbar(im, cax=axins1, orientation='vertical',ticks = ticks)

def diss_matrix(matrix1,matrix2):
    df1 = pd.read_table(matrix1,header=0,index_col=0,encoding='utf-8')
    index= list(range(0,df1.shape[0]))
    df2 = pd.read_table(matrix2,header=0,index_col=0,encoding='utf-8')
    df1.columns = index
    df2.columns = index
    df1.index = index
    df2.index = index

    '''df_c = df2 + df1'''

    #df1  = df1.fillna(0)
    #df2  = df2.fillna(0)
    #df1_z = self_zscore(df1)
    #df2_z = self_zscore(df2)
    #df1 = pd.DataFrame(data=ss.zscore(df1),index=index,columns=index)
    #df2 = pd.DataFrame(data=ss.zscore(df2),index=index,columns=index)
    #df1 = pd.DataFrame(data=StandardScaler().fit_transform(df1))
    #df2 = pd.DataFrame(data=StandardScaler().fit_transform(df2))
    df3 = self_zscore(df1) - self_zscore(df2)
    '''
    for i in index:
        if df_c.ix[i,:].isnull().values.all():
            df3.ix[i,:] = np.nan

    for i in index:
        if df_c.ix[:,i].isnull().values.all():
            df3.ix[:,i] = np.nan

    #df3  = df3.fillna(0)
    '''
    return df1,df2,df3

def self_zscore(df):
    dsc = pd.DataFrame(np.ravel(df)).describe(include=[np.number])
    df = (df - dsc.ix['mean',0])/dsc.ix['std',0]

    return df

def main():
    parser=argparse.ArgumentParser(description=__doc__,
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog='author:\t{0}\nmail:\t{1}\ndate:\t{2}\nversion:\t{3}'.format(__author__,__mail__,__date__,__version__))
    parser.add_argument('-c','--chrom',help='chrom name',dest='chrom',type=str,required=True)
    parser.add_argument('-b','--bin',help='bin size',dest='binsize',type=int,required=True)
    parser.add_argument('-s1','--sample1',help='sample1 name',dest='sample1',type=str,required=True)
    parser.add_argument('-m1','--matrix1',help='Observed_Expect.matrix',dest='matrix1',type=str,required=True)
    parser.add_argument('-s2','--sample2',help='sample2 name',dest='sample2',type=str,required=True)
    parser.add_argument('-m2','--matrix2',help='Observed_Expect.matrix',dest='matrix2',type=str,required=True)
    parser.add_argument('-start','--start',help='start point number',dest='start',type=int,default=0)
    parser.add_argument('-end','--end',help='end point number',dest='end',type=int,default=0)
    parser.add_argument('-o','--outDir',help='outDir',dest='outDir',type=str,required=True)

    args=parser.parse_args()
    #start =int(int(start)/40000)
    #end =int(int(end)/40000)

    df1,df2,df = diss_matrix(args.matrix1,args.matrix2)
    zscore_matrix = os.path.join(args.outDir,'{0}_minus_{1}_zscore_{2}_{3}.matrix'.format(args.sample1,args.sample2,args.binsize,args.chrom))
    df.to_csv(zscore_matrix,sep="\t",index=True,header=True,float_format='%0.2f')

    fig = plt.figure(figsize=(14,5),facecolor='w')
    #[axm_x, axm_y, axm_w, axm_h] = [0.1, 0.1, 0.7, 0.7]
    #ax = fig.add_axes([axm_x, axm_y, axm_w, axm_h], axisbg = 'white')
    #fig, (ax1, ax2,ax3) = plt.subplots(nrows=1, ncols=3,figsize=(12,5))

    gs = gridspec.GridSpec(1, 11)
    ax1 = plt.subplot(gs[0, 0:3])
    ax2 = plt.subplot(gs[0, 4:7])
    ax3 = plt.subplot(gs[0:,8:11])

    colors = [plt.cm.get_cmap('Reds'),'YlOrRd','PiYG_r','BrBG_r','PuOr_r','RdGy_r','coolwarm','bwr','RdYlBu_r','Spectral_r','coolwarm',mpl.cm.bwr,plt.cm.RdYlGn,'RdBu_r']
    # if args.start 
    start = int(int(args.start)/args.binsize)    
    end = df.shape[0]
    if args.end != 0:
        end = int(int(args.end)/args.binsize)

    if start < 0 or start > df.shape[0] or end < 0 or end > df.shape[0]:
        print ('start end err!')
        sys.exit(1)

    plot_contactmap(ax1,df1,colors[1],args.start,args.end,args.sample1,args.chrom,args.binsize)
    plot_contactmap(ax2,df2,colors[1],args.start,args.end,args.sample2,args.chrom,args.binsize)
    plot_pcolormesh(ax3, df,colors[3], args.sample1, args.sample2,args.chrom, args.start, args.end, args.binsize)

    for axx in [ax1, ax2,ax3]:
        pureheatmap(axx,start,end)
    
    outfile = '{0}/{1}_minus_{2}_zscore_{3}_{4}.pdf'.format(args.outDir,args.sample1,args.sample2,args.binsize,args.chrom)
    if args.start != 0 or args.end != 0:
        outfile = '{0}/{1}_minus_{2}_zscore_{3}_{4}_{5}_{6}.pdf'.format(args.outDir,args.sample1,args.sample2,args.binsize,args.chrom,args.start,args.end)

    #plt.show()
    fig.savefig(outfile)



    