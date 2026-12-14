# Doc Manager Android client

Minimal Android client: capture a photo with the system camera, pick an
image or PDF, or share images/PDFs straight into the app from any other app
(share sheet shows Doc Manager for `image/*` and `application/pdf`, single or
multiple files). Everything lands in a durable on-device queue and uploads to
the document manager server; Auto uploads queue for OCR on the server.

The UI is Material Design: a New document card (category plus capture/pick
actions), an Uploads card that starts expanded (status, queue, Upload now),
and a Server settings card at the bottom that starts collapsed. The launcher
icon comes from `res/mipmap-*/ic_launcher.png`.

## Server settings (in-app)

- **Server URL**: base URL of the document manager, e.g. `http://192.168.1.100:8080`
- **API key**: the server's `ANDROID_API_KEY` value (sent as `X-API-Key`).
  Leave blank only if the server has no key configured.
- **Category**: Auto (classify after OCR) or a specific category.

Settings persist in SharedPreferences. Documents are stored in a durable
queue under the app files directory with per-item status, attempt count, and
last error.

Uploads are automatic in two layers: an immediate foreground attempt whenever
a document is captured, picked, or shared, plus a WorkManager pass constrained
to an available network with exponential backoff that retries queued items
when connectivity returns, even if the app is not open. Android may still
defer background work for some minutes under aggressive battery saving; set
the app battery usage to unrestricted if prompt background pushes matter.
PDFs are supported end to end: the server renders each page for OCR.

Capture delegates to the system camera app (full-resolution JPEG into
`DCIM/DocManager`). There is no on-device edge cropping in v1; server-side
OCR (docTR) handles layout, and the review page shows the original image for
correction.

## Build

Requires JDK 17 and an Android SDK (platform 35).

```bash
cd android
gradle wrapper --gradle-version 9.8.2   # once, if ./gradlew is missing
./gradlew assembleDebug
# APK: app/build/outputs/apk/debug/app-debug.apk
```

Install with `adb install app/build/outputs/apk/debug/app-debug.apk` or copy
the APK to the phone and open it (allow install from unknown sources).

Signing: debug builds are signed with the debug key. For distribution, add a
release signing config and build `assembleRelease`.
