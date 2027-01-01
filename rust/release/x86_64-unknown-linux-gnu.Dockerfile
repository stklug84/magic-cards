# title: Linux x86_64 release build image
# authors:
#   - Steffen Klug <45033201+stklug84@users.noreply.github.com>
# date: 2026-11-26
# keywords: [infrastructure, release, rust]
# comment: |
#   The image rust/release/build-linux.sh compiles the x86_64 simulator
#   binaries in: PyPA's manylinux_2_28 (AlmaLinux 8, glibc 2.28), so the
#   binaries run on any Linux with glibc 2.28 or newer. The script reads
#   the FROM line and runs the image as it is; this file is never built.
#   It exists so Dependabot (the docker ecosystem in dependabot.yml) keeps
#   the tag and its digest current.
FROM quay.io/pypa/manylinux_2_28_x86_64:2027.01.01-1@sha256:25a0492751807be11cf3023bb14f61d2a92c02f517ef386af7dc3939ae416d98
