# HyperFame Native Editing and Animation Engine

**Document type:** Approved product architecture and implementation requirements  
**Status:** Approved target; implementation is not yet claimed complete  
**Applies to:** HyperFame Desktop Studio

## 1. Product decision

HyperFame must have its own **native editing and animation system** for normal, straightforward video-production work.

This native system is the default. Users must be able to create, edit, arrange and animate ordinary HyperFame projects without installing, initializing, enabling or launching HyperFrames.

**HyperFrames is optional.** It is an advanced alternative for projects that specifically need its HTML-based composition and animation capabilities. It is not the foundation of HyperFame and must not be a runtime dependency of the native editor.

## 2. Responsibility split

| Capability | HyperFame native system | Optional HyperFrames |
| --- | --- | --- |
| Normal project editing | Default | Not required |
| Scene/object arrangement | Default | Imported/synchronized only when selected |
| Basic clip operations | Default | Advanced composition workflow only |
| Simple transitions and effects | Default | Advanced effects where useful |
| Keyframe animation | Native implementation | Upstream animation runtime for HyperFrames projects |
| Browser preview | Shared HyperFame preview surface | Upstream preview/runtime through adapter |
| Ordinary export | Existing default HyperFame/AI Video Studio FFmpeg workflow | Optional render backend |
| Advanced HTML/CSS/JS compositions | Not required | Primary use case |

Do not describe HyperFrames as the native HyperFame animation engine. Do not make the HyperFrames CLI, Node.js, its browser runtime or its Git submodule mandatory for the base application.

## 3. Native editing scope

The native editor should support the everyday operations needed for simple video editing:

- Create, open, save and duplicate projects.
- Add and organize video, image, audio and text/overlay objects.
- Set object/scene order and duration.
- Trim source in/out points and adjust playback rate where supported.
- Set position, scale, rotation and opacity.
- Configure basic audio level and simple visual effects.
- Apply basic transitions and text styling.
- Preview the current project in the embedded browser panel.
- Export through the existing default HyperFame/AI Video Studio FFmpeg workflow.

The native editor owns the project data and must preserve stable IDs and asset references. Original media files must not be destructively modified by ordinary editing operations.

## 4. Native keyframe system

Implement a HyperFame-owned keyframe data model and evaluation system. It must operate without HyperFrames.

### Initial animated properties

- Position X and Y.
- Scale X and Y.
- Rotation.
- Opacity.
- Basic audio volume where applicable.
- Additional object-specific properties may be added through a versioned property registry.

### Keyframe behavior

- Add, select, move in time, edit and delete keyframes.
- Store the value for the animated property at each keyframe.
- Interpolate values deterministically between keyframes.
- Support at least linear and hold/step interpolation.
- Provide common easing presets such as ease-in, ease-out and ease-in-out.
- Define behavior before the first and after the last keyframe.
- Preserve keyframes when saving, reopening, duplicating or moving a project.
- Validate missing object IDs, unsupported properties and invalid time/value data.

Keep the keyframe schema versioned and renderer-neutral. Preview and export must interpret the same authored values and timing so that the rendered output matches the preview as closely as the supported pipeline allows.

## 5. User interface requirements

The approved Studio direction does **not** include a visible multitrack video timeline.

The normal editing experience should be organized around scenes, selected objects and their properties. Users should be able to select an object and edit its transform, appearance, audio and animation settings in the Studio inspector/panels.

A compact **selected-object keyframe panel** is allowed and required for native animation. It may contain:

- A local time ruler for the selected object.
- Animated-property rows.
- Keyframe markers.
- Current-time and keyframe value controls.
- Interpolation/easing selection.
- Add/delete keyframe actions.

This focused panel is not a general multitrack clip timeline. Do not restore the removed Timeline Editor destination or expose multi-track clip lanes.

The browser preview may provide play, pause and a simple playback seek bar. These are player controls, not a replacement editing timeline.

## 6. Preview and export architecture

- HyperFame's native project model remains the source of truth for ordinary projects.
- The embedded browser preview must display the active project's actual native composition and assets.
- Native keyframe evaluation must be reflected in preview playback and the default export path.
- The existing AI Video Studio/FFmpeg workflow remains the default export path unless a later approved architecture decision changes it.
- HyperFrames conversion/synchronization is explicit and occurs only when the user chooses the optional HyperFrames workflow.
- The remote GPU Worker remains a separate optional rendering service and must continue receiving its existing compatible project ZIP format.
- Engine-specific unsupported features must be reported before rendering; never silently discard native project data.

Do not require every export backend to support every native feature. Define and validate the supported feature set for each adapter.

## 7. Optional HyperFrames boundary

When selected, HyperFrames may provide advanced HTML/CSS/JavaScript compositions, GSAP-based animation, upstream preview, validation and rendering.

Keep it behind the existing dedicated adapter and feature gate:

- No HyperFrames imports during ordinary application startup.
- No Node.js or HyperFrames installation as a prerequisite for native editing.
- No automatic initialization of the optional Git submodule.
- No silent migration of native projects into HyperFrames format.
- Preserve native project data as the source of truth; generated HyperFrames workspaces are derived/synchronized artifacts.
- Missing or disabled HyperFrames must not block project creation, native editing, native keyframes, preview or the default export workflow.

## 8. Implementation sequence

1. Define the versioned native project/object/property/keyframe schema.
2. Implement deterministic keyframe evaluation and interpolation.
3. Connect native editing operations to the shared active project context.
4. Build selected-object property and keyframe controls without a multitrack timeline.
5. Connect native composition updates to the embedded browser preview.
6. Connect the same native animation evaluation to the default FFmpeg export path.
7. Add adapter capability checks for optional HyperFrames and GPU Worker exports.
8. Test ordinary editing and keyframe workflows with HyperFrames absent, disabled and unavailable.
9. Test optional HyperFrames conversion/rendering independently without changing the native source project.

## 9. Acceptance criteria

- [ ] HyperFame launches and supports ordinary editing with HyperFrames absent.
- [ ] Native project creation, save, reopen and editing do not require Node.js.
- [ ] Users can add and edit the initial native keyframe properties.
- [ ] Interpolation and easing are deterministic across save/reopen.
- [ ] The selected-object keyframe panel is available without a multitrack timeline.
- [ ] Browser preview reflects native edits and keyframe animation.
- [ ] Default export uses the native project data and existing default FFmpeg workflow.
- [ ] HyperFrames is activated only when explicitly selected.
- [ ] Disabling or removing HyperFrames does not affect native editing, keyframes, preview or default export.
- [ ] Optional engine preflight reports unsupported features before submission.
- [ ] Original media remains unmodified by ordinary editing operations.

## 10. Implementation status note

This document records the approved architecture and target behavior. It does not claim that the native editing UI, keyframe editor, animation evaluator or live preview integration are already implemented. Track implementation progress in [IMPLEMENTATION_STATUS.md](../development/IMPLEMENTATION_STATUS.md).
