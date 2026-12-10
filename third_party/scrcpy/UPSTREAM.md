# Upstream source provenance

This directory contains source files copied from the official scrcpy project.

- Project: https://github.com/Genymobile/scrcpy
- Version: v5.0.1
- Commit: a60891aea193d92e7e5c3942700eca63f9d19a5f
- Imported scope: Android server source, Android manifest/AIDL, and original server build metadata.
- Imported source: all 91 Android server Java source files, Android manifest, both AIDL interfaces, and the upstream Gradle/ProGuard/Meson server build metadata.
- Local modifications: `Options.java` defaults audio and control to disabled; `Options.applyPenroseSessionPolicy()` forces audio off; `Server.java` applies this policy before starting capture. Control remains possible only when the host explicitly sets `control=true` after Penrose authorization. These modifications are covered by `PenroseSessionPolicyTest.java`.
- The upstream host C client has not yet been imported or replaced. The current repository does not yet contain a functioning video transport or browser stream.
- Licence: Apache License 2.0. See `LICENSE` in this directory.

Penrose-specific integration and modifications will be maintained separately and recorded here. Do not remove upstream copyright headers. When modifying imported files, document the change and retain required attribution and licence notices. Audit transitive build dependencies independently before distributing compiled artifacts.
