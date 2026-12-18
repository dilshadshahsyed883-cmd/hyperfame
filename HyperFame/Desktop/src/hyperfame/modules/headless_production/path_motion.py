# SPDX-License-Identifier: AGPL-3.0-or-later
"""Independent Smart Motion port of SceneBuilder canvas_motion.rs.

Source: SceneBuilder worker pin c1998ec8d4c0e2a54b310222464d4fc6703bb2ea.
Generate the native visible-frame key stream; no external runtime required.
"""
from math import ceil, floor, sin, cos, exp, sqrt, pi, isfinite
from .physics_motion import clamp, spring

NAMES = ("Top Left", "Top Right", "Bottom Left", "Bottom Right", "Center Pop",
         "Zoom Left", "Zoom Center", "Zoom Right", "Reverse Corner", "Slide Left",
         "Slide Right", "Slide Top", "Slide Bottom", "Diagonal", "Spring Settle",
         "Documentary", "Fade Scale", "Alternating", "Breathing Loop", "In Hold Out",
         "Focus Journey", "Orbit In", "Spiral Zoom", "S Curve Glide", "Boomerang Return",
         "Push Pull Zoom", "Floating Loop", "Edge Sweep", "Arc Drift", "Pinball Journey",
         "Corner Relay", "Staircase Motion", "Wave Surf", "Magnetic Dock", "Rail Switch")
PATHS = dict(zip((*range(9,30), *range(45,59)), NAMES))
PROPERTIES = ("scale", "offsetX", "offsetY", "opacity")
ANCHORS = {
    0: ((-.32,-.32),(0,0)), 1: ((.32,-.32),(0,0)),
    2: ((-.32,.32),(0,0)), 3: ((.32,.32),(0,0)),
    5: ((-.32,0),(-.04,0)), 7: ((.32,0),(.04,0)),
    8: ((-.32,-.32),(0,0)), 9: ((-.38,0),(0,0)), 10: ((.38,0),(0,0)),
    11: ((0,-.38),(0,0)), 12: ((0,.38),(0,0)), 13: ((-.32,-.32),(.04,.04)),
    14: ((-.18,.04),(0,0)), 15: ((-.03,0),(.03,0)), 17: ((-.32,-.32),(0,0)),
    20: ((-.32,0),(.32,0)), 24: ((-.3,-.12),(.3,.18)),
}


def smooth(t):
    t=clamp(t,0.,1.)
    return t*t*(3-2*t)


def smoother(t):
    t=clamp(t,0.,1.)
    return t**3*(t*(t*6-15)+10)


def lerp(a,b,q):
    return tuple(x+(y-x)*q for x,y in zip(a,b))


def rounded(x):
    return floor(x+.5)


def path_at(n,t,a,b,speed,intensity,seconds):
    if n==21:
        r=.3*(1-t); return r*cos(1.5*pi*t),r*sin(1.5*pi*t)
    if n==22:
        r=.32*(1-t); return r*cos(3*pi*t),r*sin(3*pi*t)
    if n==23:return -.3+.6*t,.2*(2*t-1)*sin(pi*t)
    if n==24:return lerp(a,b,smooth(1-abs(2*t-1)))
    if n==25:return 0.,0.
    if n==26:
        q=2*pi*clamp(rounded(speed*2),1,5)*t
        return .12*sin(q),.06*(cos(q)-1)
    if n==27:return -.38+.76*t,0.
    if n==28:return -.3+.6*t,-.22*sin(pi*t)
    if n in (29,30):
        spots=([(-.3,-.25),(.3,.25),(-.3,.25),(0.,0.)] if n==29 else
               [(-.3,-.3),(.3,-.3),(.3,.3),(-.3,.3),(0.,0.)])
        leg=t*(len(spots)-1); i=min(floor(leg),len(spots)-2)
        return lerp(spots[i],spots[i+1],smooth(leg-i))
    if n==31:
        q=t*6; step=min(floor(q),5); nxt=smooth((q-step)/.75)
        return min(.3,-.3+((step+1)//2)*.2+(.2*nxt if step%2==0 else 0)),min(.3,-.3+(step//2)*.2+(.2*nxt if step%2 else 0))
    if n==32:return -.35+.7*t,.15*sin(4*pi*t)
    if n==33:return (.32*smooth(t/.25) if t<.25 else .32 if t<.6 else .32*(1-smooth((t-.6)/.4))),0.
    if n==34:return -.34+.68*t,-.22+.44*smooth((t-.42)/.16)
    if n==20:
        hold=clamp(.5/seconds,0.,.8); span=(1-hold)/2
        return lerp(a,(0.,0.),smooth(t/span)) if t<span else (0.,0.) if t<span+hold else lerp((0.,0.),b,smooth((t-span-hold)/span))
    if n==17:
        x,y=lerp(a,b,t);return x+.08*sin(2*pi*t)*(1-t),y+.04*sin(4*pi*t)*(1-t)
    if n==14:
        damp=clamp(.5/intensity,.2,.95)
        residual=spring(t,1.,0.,12*damp,12*sqrt(1-damp*damp))
        return lerp(a,b,1-residual*(1-smoother(t)))
    return lerp(a,b,t)


def path_keys(index,base,seconds,frame,settings):
    limits={"startScale":(1.,2.,1.),"middleScale":(1.,2.,1.12),"endScale":(1.,2.,1.04),
            "peakTime":(.2,.8,.5),"strength":(0.,2.,.65),"speed":(.25,3.,1.),"intensity":(.2,2.,1.),
            "duration":(.1,1.,1.)}
    if set(settings)-set(limits):raise ValueError("Unsupported Smart Motion setting.")
    values={}
    for key,(lo,hi,default) in limits.items():
        v=settings.get(key,default)
        if isinstance(v,bool) or not isinstance(v,(int,float)) or not isfinite(v) or not lo<=v<=hi:
            raise ValueError(f"Smart Motion {key} must be {lo}–{hi}.")
        values[key]=v
    n=NAMES.index(PATHS[index]); last=ceil(seconds/frame-1e-9)-1
    if last<2:raise ValueError("Smart Motion requires at least three visible frames.")
    active=clamp(ceil(last*values["duration"]),2,last)
    peak=clamp(rounded(active*values["peakTime"]),1,active-1)
    steps=min(active,190 if n in (18,22,26,29,32) else 96)
    frames={rounded(i*active/steps) for i in range(steps+1)}|{peak}
    entry=max(1,rounded(active*.25)); exit_at=active-entry
    if n==19:frames.update((entry,exit_at))
    a,b=ANCHORS.get(n,((0.,0.),(0.,0.)))
    keys=[]
    for f in sorted(frames):
        u=f/active; p=peak/active; first=u<=p
        q=u/p if first else (u-p)/(1-p)
        s0,s1=(values["startScale"],values["middleScale"]) if first else (values["middleScale"],values["endScale"])
        scale=s0+(s1-s0)*smooth(q)
        gate=smoother(q/.15)*smoother((1-q)/.15)
        if n==4:scale+=(.10*sin(pi*q) if first else .035*sin(2*pi*q))*(1-q)*gate
        if n==14:scale+=.075*sin(3*pi*q)*exp(-2*q)*(1-q)*gate
        if n==25:scale+=.075*sin(2*pi*q)*sin(pi*q)*gate
        if n==18:
            cycles=clamp(rounded(seconds*values["speed"]/3),1,12)
            scale+=.12*values["strength"]*sin(2*pi*cycles*u)**2*u*(1-u)*abs(u-p)*smoother(abs(u-p)/.1)
        scale=clamp(scale,1,2)
        x,y=path_at(n,smooth((1-u if n==8 else u)**(1/values["speed"])),a,b,values["speed"],values["intensity"],seconds)
        origin=clamp(base["scale"],.05,8)
        target=clamp(origin*scale,.05,8); room=max(0.,(target/origin-1)/2)
        opacity=base["opacity"]
        if n==16:opacity*=smooth(u)
        if n==19:opacity*=smooth(f/entry)*(1-smooth((f-exit_at)/entry))
        pose=(target,clamp(base["offsetX"]+clamp(x*values["strength"],-room,room),-3,3),
              clamp(base["offsetY"]+clamp(y*values["strength"],-room,room),-3,3),opacity)
        for prop,v in zip(PROPERTIES,pose):
            keys.append(dict(property=prop,at=f*frame/seconds,value=v,ease=[0.,0.,1.,1.]))
    return keys
