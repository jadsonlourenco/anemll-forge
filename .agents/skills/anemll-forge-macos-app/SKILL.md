---
name: anemll-forge-macos-app
description: Build, deploy and start AnemllForgeMac without pitfalls.
version: 0.1.0
author: Jadson Lourenco (jadsonlourenco), Hermes Agent
license: MIT
platforms: [macos]
metadata:
  hermes:
    tags: [anemll-forge, macos, xcode, sandbox, preferences]
---

# AnemllForgeMac build & start

Pitfalls when building the Swift macOS app (`research/qwen4/ios_qwen4_verify/AnemllForge.xcodeproj`, scheme `AnemllForgeMac`) and starting it as an OpenAI server from the host script.

## When to use

- Rebuilding or redeploying `AnemllForgeMac.app` after code changes.
- The app logs `verify FAIL ... Code 257 ... metadata.json` (`Operation not permitted`) or loops `PURGE_AND_RECOMPILE`.
- The app boots with the wrong context/KV format (e.g. `ctx=16384 kv=fp16` instead of `131072/kv8`).

## 1. Build without the sandbox entitlement

A default `xcodebuild` build signs "Sign to Run Locally" and embeds `AnemllForge/AnemllForgeMac.entitlements` (`com.apple.security.app-sandbox=true`). A sandboxed app cannot read the weights outside its container (`~/.anemll-forge/weights/...`): every bundle verify fails with `NSFileReadNoPermission` on `metadata.json`, and ANE cache recompiles repeatedly (~100 s).

Build with code signing disabled:

```
xcodebuild -project research/qwen4/ios_qwen4_verify/AnemllForge.xcodeproj \
  -scheme AnemllForgeMac -configuration Release \
  -derivedDataPath .DerivedData CODE_SIGNING_ALLOWED=NO build
```

Check the result (must be linker-signed with no embedded entitlements):

```
codesign -dv .DerivedData/Build/Products/Release/AnemllForgeMac.app        # Identifier=AnemllForgeMac, flags=adhoc,linker-signed
codesign -d --entitlements :- .DerivedData/Build/Products/Release/AnemllForgeMac.app   # must print no plist
```

Deploy with backup:

```
APP=~/.anemll-forge/app
[ -e "$APP/AnemllForgeMac.app" ] && mv "$APP/AnemllForgeMac.app" "$APP/AnemllForgeMac.app.bak-$(date +%Y%m%d)"
ditto .DerivedData/Build/Products/Release/AnemllForgeMac.app "$APP/AnemllForgeMac.app"
```

## 2. Host vs container preferences

- The unsandboxed app stores settings in `~/Library/Preferences/com.anemll.forge.plist` (keys `q4_ane_max_ctx`, `q4_kv_cache_format`, `q4_ane_target_total_ram_gb`, `q4_ane_thinking_level`, ...).
- Running a **sandboxed** build once writes a separate copy under `~/Library/Containers/com.anemll.forge/Data/Library/Preferences/com.anemll.forge.plist`. `defaults read com.anemll.forge` may show that container copy while the unsandboxed app reads the host plist.
- Symptom: app boots `ctx=16384 ... kv=fp16` (or default RAM/thinking) although the saved settings say 128K/kv8. Restore the host copy:

```
cp ~/Library/Containers/com.anemll.forge/Data/Library/Preferences/com.anemll.forge.plist \
   ~/Library/Preferences/com.anemll.forge.plist
killall cfprefsd
```

Then start the app again.

## 3. Start / verify / stop (server mode)

```
/Volumes/EXTERNAL/DEVELOPMENT/start-anemll.sh -d      # background; logs: ~/.anemll-forge/state-anemll/{serve,daemon}.log
curl -s http://127.0.0.1:8080/health                  # real ctx / kv_cache_dtype live here
curl -s http://127.0.0.1:8080/v1/models
/Volumes/EXTERNAL/DEVELOPMENT/start-anemll.sh --stop  # always stop when the test is over
```

The script's "Ready: ... ctx=131072 KV=kv8" line is fixed text, not the app's actual values — trust `/health` (`ctx`, `kv_cache_dtype`). The script does not export ctx/KV; the app takes them from preferences.

## Pitfalls

- First launch after a CoreAI cache purge recompiles the vision bundles (~100 s total); not an error.
- M4 16 GB with KV8 at 128K: expected boot banner `QSA KV=1430.0 MiB (ctx=131072, fmt=kv8)`.
- Do not start the server unless asked; a smoke test in `/health` plus one `/v1/chat/completions` (finish_reason `stop`) proves the build.

## Verification

- `codesign -d --entitlements :-` prints no entitlements for the deployed app.
- `/health` reports `status: ok` with the intended `ctx` and `kv_cache_dtype`.
- After `--stop`, `pgrep -fl AnemllForgeMac` returns nothing.
