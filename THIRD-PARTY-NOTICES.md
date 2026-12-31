# External components

The [project license](LICENSE) covers original RA2-use work as described
in [NOTICE](NOTICE). No game files, third-party SDK headers, runtime
extensions or prebuilt control DLL are included in the public distribution.

| Component | Relationship and license status |
| --- | --- |
| [YRpp](https://github.com/Phobos-developers/YRpp/tree/8ed273522918b9eb81bd4d7af53211780a830984) | The x86 build fetches a pinned checkout separately. We found no project-wide license at this revision. [QueueClass.h](https://github.com/Phobos-developers/YRpp/blob/8ed273522918b9eb81bd4d7af53211780a830984/QueueClass.h) carries a TS++ GPL-3.0-or-later notice. It appears in compiler dependencies. This does not establish the terms of other headers. |
| [Syringe](https://github.com/Ares-Developers/Syringe#license) | User-provided runtime. The upstream API header is covered by the upstream LGPL terms. The host includes the copy supplied by YRpp. Its provenance and binary redistribution obligations require separate review. |
| Yuri’s Revenge, mods, maps and CnCNet components | Supplied by the user under their respective terms. No rights in these works are granted here. Gameplay recordings illustrate testing only. |
| Windows SDK and Media Foundation | The recorder uses Windows system APIs. No Microsoft SDK, codec or runtime installer is bundled. |
| Python, setuptools, pytest, Ruff, CMake, Ninja, Git and skills CLI | External interpreter, build, test or installation tools. The Python runtime package uses only the standard library. |

Before distributing a locally built control DLL, establish rights to all
incorporated materials and satisfy applicable notices and source obligations.
For the recorder, wheel and Skill archive, the corresponding source and
build instructions are in the same release tag. See [build instructions](README.md#build-from-source).
