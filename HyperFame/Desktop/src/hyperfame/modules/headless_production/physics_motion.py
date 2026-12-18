# SPDX-License-Identifier: AGPL-3.0-or-later
"""Python port of SceneBuilder concat-project/src/physics_motion.rs and motion_math.rs.

Upstream: dilshadshahsyed883-cmd/scenebuilder, worker pin
c1998ec8d4c0e2a54b310222464d4fc6703bb2ea. Native GPU clip keys are the output.
"""
from math import ceil, floor, cos, sin, exp, sqrt, pi, isfinite

PHYSICS = {
    0: ("Spring Zoom", ("scale",)), 1: ("Pendulum", ("rotation",)),
    2: ("Gravity Bounce", ("offsetY",)), 3: ("Elastic Pop", ("scale",)),
    4: ("Inertia Glide", ("offsetX",)), 5: ("Damped Shake", ("rotation",)),
    30: ("Spring Slide", ("offsetX",)), 31: ("Floating Bob", ("offsetY",)),
    32: ("Recoil Kick", ("offsetX", "rotation")),
    33: ("Spiral Zoom", ("scale", "rotation")),
    34: ("Orbit Motion", ("offsetX", "offsetY")),
    35: ("Zigzag Drift", ("offsetX", "offsetY")),
    36: ("Tumble Settle", ("rotation", "scale")),
}


def clamp(v, lo, hi):
    return min(hi, max(lo, v))


def spring(t, displacement, velocity, decay, frequency):
    phase = frequency * t
    return exp(-decay*t) * (displacement*cos(phase) +
                            (velocity+decay*displacement)/frequency*sin(phase))


def physics_value(index, prop, base, t, strength, duration, speed, intensity):
    u = min(1., t/duration)*speed
    b = base[prop]
    if index >= 30:
        u = min(1., u)
    fade = exp(-5*u/intensity)
    release = lambda decay, freq: spring(u, 1., 0., decay, freq)
    if index == 0:
        zeta = clamp(.45/intensity,.05,.95)
        response = 1-spring(u,1.,0.,zeta*18,18*sqrt(1-zeta*zeta))
        v = b*(1+.12*response)
    elif index == 1:
        v = b+9*release(4.5/intensity,6*pi)
    elif index == 2:
        h, fall = .18, .32
        g=2*h/fall**2
        if u<fall:
            v=b-h+.5*g*u*u
        else:
            remaining=u-fall
            restitution=clamp(.56*intensity,.1,.95)
            velocity=sqrt(2*g*h)*restitution
            lift=0.
            for _ in range(12):
                flight=2*velocity/g
                if remaining<flight:
                    lift=max(0.,velocity*remaining-.5*g*remaining**2)
                    break
                remaining-=flight
                velocity*=restitution
            v=b-lift
    elif index == 3:
        v=b*(1+spring(u,-.17,0.,5/intensity,19.))
    elif index == 4:
        v=b-.14*(exp(-5*u/intensity)-exp(-5/intensity))
    elif index == 5:
        v=b+exp(-5.5*u/intensity)*(5*sin(23*u)+1.5*sin(39*u))
    elif index == 30:
        v=b-.18*release(5/intensity,6*pi)
    elif index == 31:
        v=b+.045*sin(4*pi*u)
    elif index == 32:
        lag=u-.06*(1-exp(-u/.06))
        v=b+spring(u,0.,-.085*3*pi,5/intensity,3*pi) if prop=="offsetX" else b-9*exp(-5*lag/intensity)*sin(3*pi*lag)
    elif index == 33:
        v=b*(1+.16*(1-exp(-6*u))) if prop=="scale" else b+15*fade*sin(5*pi*u)
    elif index == 34:
        v=b+.08*(cos(2*pi*u)-1) if prop=="offsetX" else b+.06*sin(2*pi*u)
    elif index == 35:
        v=b+.10*fade*sin(4*pi*u) if prop=="offsetX" else b+.04*fade*sin(8*pi*u)
    elif index == 36:
        v=b+20*release(5/intensity,5*pi) if prop=="rotation" else b*(1+.12*release(5/intensity,4*pi))
    else:
        raise ValueError("Unknown physics preset")
    return b+(v-b)*strength


def physics_keys(index, base, seconds, frame, settings):
    limits = {"strength":(.1,2.), "duration":(.1,1.), "speed":(.25,3.), "intensity":(.2,2.)}
    if set(settings)-set(limits):
        raise ValueError("Unknown physics animation parameter")
    controls={}
    for key,(lo,hi) in limits.items():
        value=settings.get(key,1.)
        if isinstance(value,bool) or not isinstance(value,(float,int)) or not isfinite(value) or not lo<=value<=hi:
            raise ValueError(f"Physics {key} must be {lo}–{hi}")
        controls[key]=value
    last=ceil(seconds/frame-1e-9)-1
    minimum=2 if index>=30 else 1
    if last<minimum:
        raise ValueError("Physics animation requires more visible frames")
    active=clamp(ceil(last*controls["duration"]),minimum,last)
    steps=min(active,ceil((96 if index>=30 else 64)*max(1.,controls["speed"])),240)
    frames=sorted({floor(i*active/steps+.5) for i in range(steps+1)}|{last})
    keys=[]
    for prop in PHYSICS[index][1]:
        for pos in frames:
            value=physics_value(index,prop,base,pos/last,**controls)
            bounds={"scale":(.05,8.),"offsetX":(-3.,3.),"offsetY":(-3.,3.),"rotation":(-360.,360.)}
            keys.append({"property":prop,"at":pos*frame/seconds,
                         "value":clamp(value,*bounds[prop]),"ease":[0.,0.,1.,1.]})
    return keys
