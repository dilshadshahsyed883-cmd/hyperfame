# SPDX-License-Identifier: AGPL-3.0-or-later
"""Native Canvas layout port from SceneBuilder concat-project/src/canvas_preset.rs.
Pinned upstream: c1998ec8d4c0e2a54b310222464d4fc6703bb2ea.
The Python editor emits normal native shapes, media clips and viewport metadata.
"""
from copy import deepcopy
from hashlib import sha256
from math import cos, sin, radians, isfinite

from hyperfame.core.timeline import TimelineClip, TimelineTrack

# SceneBuilder's eight active factory compositions.
CANVAS = {
    1: ("Canvas 1", (.04,.035,.92,.80), "source", "#000000", "#ff153a", .006, 0.,0.,0.,0.,0.),
    3: ("Adaptive Blur", (.025,.015,.95,.90), "blur", "#000000", "#00000000", 0.,0.,0.,0.,0.,0.),
    4: ("Gallery Mat", (.09,.12,.82,.76), "color", "#e4e0d6", "#f8f7f2", .008,0.,0.,0.,0.,0.),
    5: ("Floating Card", (.08,.10,.84,.76), "color", "#152336", "#00000000", 0.,.025,.38,.018,0.,0.),
    6: ("Photo Print", (.10,.08,.80,.70), "color", "#25303a", "#00000000", 0.,0.,0.,0.,.10,-3.),
    13: ("Diagonal Cut", (.12,.10,.76,.80), "color", "#111827", "#f1f5f9", .004,0.,0.,0.,0.,0.),
    15: ("Browser Window", (.10,.22,.80,.66), "color", "#182437", "#cbd5e1", .004,.008,0.,0.,0.,0.),
    16: ("Taped Memory", (.15,.13,.70,.68), "color", "#d6c5aa", "#fff9ed", .014,0.,.22,.012,0.,-3.),
}
KEYS=("canvasViewportV1","background","canvasRole","mask","background_color")


def native_of(clip):
    return clip.properties.get("concat_native_clip", {})


def is_companion(clip):
    return bool(native_of(clip).get("canvasOwner"))


def background_targets(timeline):
    """Original editable pictures on the GPU renderer's lowest visible media lane."""
    picture_tracks = {c.track_id for c in timeline.clips
                      if c.kind in {"image", "video"} and not is_companion(c)}
    lane = next((t for t in timeline.tracks if t.visible and t.track_id in picture_tracks), None)
    if lane is None or lane.locked:
        return set()
    return {c.clip_id for c in timeline.clips if c.track_id == lane.track_id
            and c.kind in {"image", "video"} and not is_companion(c)
            and not c.properties.get("compound_group_id") and not c.properties.get("canvas")
            and not c.properties.get("canvasViewportV1")
            and not native_of(c).get("canvasPreset") and not native_of(c).get("canvasViewportV1")}


def ident(*parts):
    return "hfcanvas-"+sha256("\0".join(parts).encode()).hexdigest()[:24]


def remove_owned(timeline, clip):
    state=clip.properties.get("headless_canvas_original")
    companions=[c for c in timeline.clips if native_of(c).get("canvasOwner")==clip.clip_id]
    if companions and not isinstance(state,dict):
        raise ValueError("Imported Canvas companions must be cleared in their original editor.")
    if any(next(t for t in timeline.tracks if t.track_id==c.track_id).locked for c in companions):
        raise ValueError("A Canvas companion track is locked.")
    members={c.clip_id for c in companions}
    timeline.clips[:]=[c for c in timeline.clips if c.clip_id not in members]
    used={c.track_id for c in timeline.clips}
    timeline.tracks[:]=[t for t in timeline.tracks if not(t.track_id.startswith("hfcanvas-") and t.track_id not in used)]
    for i,t in enumerate(timeline.tracks): t.order=i
    if state:
        native=native_of(clip)
        # The two legacy simple layouts never replaced authored masks.
        keys = tuple(k for k in KEYS if k != "mask") if native.get("canvasPreset",{}).get("presetNumber") in (7,8) else KEYS
        for key in keys:
            native.pop(key,None)
            clip.properties.pop(key,None)
        native.update(deepcopy(state.get("native",{})))
        clip.properties.update(deepcopy(state.get("properties",{})))
        clip.properties.pop("headless_canvas_original",None)
    native_of(clip).pop("canvasPreset",None)
    clip.properties.pop("canvas",None)


def canvas_settings(settings, default_size=120.):
    """Shared percentage scale and relative vertical frame displacement."""
    if set(settings)-{"pictureSize", "positionY"}:
        raise ValueError("Unsupported Canvas setting")
    percent=settings.get("pictureSize",default_size)
    position=settings.get("positionY",0.)
    if isinstance(percent,bool) or not isinstance(percent,(float,int)) or not isfinite(percent) or not 40<=percent<=130:
        raise ValueError("Picture size must be 40–130%.")
    if isinstance(position,bool) or not isinstance(position,(float,int)) or not isfinite(position) or not -.5<=position<=.5:
        raise ValueError("Y position must be -50–50%.")
    return percent, position


def shifted_center_y(center, height, position, margin=0., bottom_extra=0.):
    """Move the whole picture frame within the usable canvas, not its source crop."""
    low=height/2+margin
    high=1-height/2-margin-bottom_extra
    if high<low:
        return center
    return min(high,max(low,center+position))


def apply_canvas(project,timeline,clip,number,settings):
    if is_companion(clip):
        raise ValueError("Canvas companion clips are protected.")
    percent, position=canvas_settings(settings)
    name,(x,y,w,h),bg,color,border,bw,radius,shadow,offset,mat,rotation=CANVAS[number]
    native=clip.properties.setdefault("concat_native_clip",{})
    remove_owned(timeline,clip)
    if native.get("mask") or clip.properties.get("mask"):
        raise ValueError("Canvas would replace an authored mask.")
    clip.properties["headless_canvas_original"]={
        "native":{k:deepcopy(native[k]) for k in KEYS if k in native},
        "properties":{k:deepcopy(clip.properties[k]) for k in KEYS if k in clip.properties}}
    cx,cy=x+w/2,y+h/2
    extent=bw+(offset if shadow else 0)
    factor=min(percent/100, min(2*min(cx-extent,1-cx-extent)/w,
                          2*min(cy-extent,1-cy-extent-mat)/h)*(1-1e-12))
    if min(w*factor,h*factor)<.05: raise ValueError("Insufficient Canvas space.")
    w,h=w*factor,h*factor
    cw,ch=project["settings"]["width"],project["settings"]["height"]
    asset=next((a for a in project["assets"] if a["asset_id"]==clip.asset_id),{})
    sw,sh=asset.get("width") or 0,asset.get("height") or 0
    if min(sw,sh)<=0 or max(sw,sh)/min(sw,sh)>4: raise ValueError("Probe valid media dimensions (up to 4:1 aspect) before applying Canvas.")
    fit=min(cw/sw,ch/sh)
    scale=min(w*cw/(sw*fit),h*ch/(sh*fit))
    w,h=sw*fit*scale/cw,sh*fit*scale/ch
    cy=shifted_center_y(cy,h,position,extent,mat)
    x,y=cx-w/2,cy-h/2
    if x<bw*ch/cw-1e-8 or y<bw-1e-8 or x+w+bw*ch/cw>1+1e-8 or y+h+bw>1+1e-8:
        raise ValueError("Canvas border exceeds frame.")
    for key in KEYS:
        clip.properties.pop(key,None);native.pop(key,None)
    native.update(canvasPreset={"presetNumber":number,"settings":deepcopy(settings)},
                  canvasViewportV1={"version":1,"scale":scale,"x":cx-.5,"y":cy-.5,"width":w,"height":h,
                                    "rotation":rotation,"radius":radius})
    clip.properties["canvas"]=deepcopy(native["canvasPreset"])

    # Each role has one reusable lane per original track. IDs are deterministic
    # so revision-bound dry run and commit produce identical projects.
    def lane(role, before=True):
        id=ident(clip.track_id,role)
        if not any(t.track_id==id for t in timeline.tracks):
            i=next(i for i,t in enumerate(timeline.tracks) if t.track_id==clip.track_id)
            timeline.tracks.insert(i if before else i+1,TimelineTrack("Canvas "+role,kind="overlay",track_id=id,muted=True))
        for i,t in enumerate(timeline.tracks): t.order=i
        return id
    def add(role, data, kind="overlay", before=True, opacity=1.):
        id=ident(clip.clip_id,role)
        data.update(canvasOwner=clip.clip_id,canvasRole=role)
        props={"concat_native_clip":data,"concat_native_kind":"shape" if kind=="overlay" else kind}
        timeline.clips.append(TimelineClip(clip.asset_id if kind!="overlay" else "concat-native:"+id,
            lane(role,before),clip.start,clip.duration,kind=kind,clip_id=id,source_in=clip.source_in if kind!="overlay" else 0.,
            playback_rate=clip.playback_rate if kind!="overlay" else 1.,volume=0.,opacity=opacity,label="Canvas "+role,properties=props))
    background={"kind":"color","color":color} if bg=="color" else {"kind":"blur","amount":0. if bg=="source" else .75}
    backdrop={"background":background,"muted":True,
              "mask":{"shape":"rectangle","width":4.,"height":4.,"invert":True},
              "keys":[]}
    for key in ("speedCurve","flipH","flipV"):
        if key in native: backdrop[key]=deepcopy(native[key])
    add("backdrop",backdrop,clip.kind)
    def rect(role,rx,ry,rw,rh,fill,rad=0.,op=1.,rot=0.,before=True):
        right,bottom=min(1.,rx+rw),min(1.,ry+rh)
        rx,ry=max(0.,rx),max(0.,ry)
        rw,rh=right-rx,bottom-ry
        if min(rw,rh)<.005:return
        add(role,{"offsetX":rx+rw/2-.5,"offsetY":ry+rh/2-.5,"rotation":rot,
                  "shape":{"kind":"square","width":rw,"height":rh,"cornerRadius":rad,"fill":fill,"stroke":"","strokeWidth":0.}},
            before=before,opacity=op)
    if number==13:
        rect("diagonalLeft",0,0,.32,1,"#263d66",rot=18.)
        rect("diagonalRight",.74,0,.26,1,"#943c56",rot=18.)
        rect("diagonalHighlight",.09,0,.025,1,"#efb454",rot=18.)
    if number==15:
        header=min(y,.075)
        rect("browserShell",x-.018,y-header,w+.036,h+header+.018,"#d9e2ee",.012)
        rect("browserHeader",x-.018,y-header,w+.036,header,"#34465e",.007)
        dh=min(header*.24,.018);dw=dh*ch/cw
        for i,(role,fill) in enumerate((("browserDotRed","#f87171"),("browserDotAmber","#fbbf24"),("browserDotGreen","#4ade80"))):
            if dh>=.005:rect(role,x+i*dw*1.8,y-header*.62,dw,dh,fill,dh)
    if number==16:
        tw,th=min(w*.32,.18),min(h*.13,.065)
        angle=radians(rotation)
        for role,tx,rot in (("tapeLeft",x+tw*.30,rotation-16),("tapeRight",x+w-tw*.30,rotation+16)):
            dx,dy=(tx-cx)*cw/ch,y+th*.14-cy
            lx,ly=cx+(dx*cos(angle)-dy*sin(angle))*ch/cw,cy+dx*sin(angle)+dy*cos(angle)
            rect(role,lx-tw/2,ly-th/2,tw,th,"#f4e1ad",.002,.88,rot,False)
    if shadow:
        rect("shadow",x+offset,y+offset,w,h,"#000000",radius,shadow,rotation)
    if mat:
        rect("mat",x-.02,y-.02,w+.04,h+.02+mat,"#ffffff",radius,1.,rotation)
    if bw:
        border_x=bw*ch/cw
        rect("frame",x-border_x,y-bw,w+2*border_x,h+2*bw,border,radius+bw,1.,rotation)
