# Device package format

`devices/<id>/package/` holds everything injected into a GSI for this phone. It's **data only**: files and build.prop lines. `./rl inject` validates it and refuses anything outside these rules.

## manifest.json

```json
{
  "props": {
    "persist.sys.phh.example": "true"
  },
  "files": [
    {
      "src": "firmware:system_ext/priv-app/ImsService/ImsService.apk",
      "dest": "/system/system_ext/priv-app/ImsService/ImsService.apk",
      "mode": "0644",
      "context": "u:object_r:system_file:s0",
      "why": "decision 007; dossier candidates.ims"
    },
    {
      "src": "pkg:files/privapp-permissions-ims.xml",
      "dest": "/system/etc/permissions/privapp-permissions-ims.xml"
    }
  ],
  "overlays": ["overlays/A04eBrightness"]
}
```

(The prop name above is a placeholder, not a real TrebleDroid prop.)

- `props` are appended to the image's `/system/build.prop` inside one freehop block. Re-injecting replaces the block. They are merged over `rules-applied.json` props, so the package wins.
- `files[].src` prefixes:
  - `pkg:` is relative to `devices/<id>/package/`. Use it for files you author, like permission XMLs.
  - `firmware:` is relative to `work/firmware/<id>/extracted/`. Use it for OEM blobs, which stay on the user's machine and are never committed.
- `dest` is the runtime path. It must start with `/system/` and contain no `..`. On a GSI, `/product` and `/system_ext` are `/system/product` and `/system/system_ext`.
- `mode` defaults to `0644`. setuid and setgid are refused. `context` defaults to `u:object_r:system_file:s0`. Copy a different label only from the image's own `plat_file_contexts`, as evidence.
- `overlays` are built by `./rl overlay build <id> <Name>` from `overlays/<Name>/` (AndroidManifest.xml + res/). They install to `/system/product/overlay/<Name>.apk`. A static RRO manifest targets `android` (or the app being overlaid) with `android:isStatic="true"`. Copy the structure from a real overlay in `refs/vendor_hardware_overlay`.
- Add a `why` to every entry pointing at the decision or evidence. Inject ignores the field; it's for the next reader.

## diff-exceptions.json

`devices/<id>/diff-exceptions.json` lists regressions accepted as walls:

```json
[
  {"fact": "services", "item": "knox*", "reason": "Samsung Knox, hardware e-fuse; catalog §4", "evidence": "research/gsi-quirk-catalog.md:119"}
]
```

`item` is an fnmatch glob. Every entry needs a `reason` that names a wall and its evidence. An exception records a fact about the world, so it never stands in for a fix.

## EROFS

Inject writes ext4 only. EROFS cannot be modified in place, and repacking it correctly needs the image's file contexts and fs_config. This proof of concept doesn't do that yet. Options for an EROFS GSI: flash it unmodified (empty package), ask the human for an ext4 build, or extend `freehop/inject.py` with tests.
