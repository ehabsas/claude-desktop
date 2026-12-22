#!/usr/bin/env bash
set -euo pipefail

rpm_file=${1:?Usage: validate-install-transaction.sh PACKAGE.rpm EXPECTED_ARCH}
expected_arch=${2:?Usage: validate-install-transaction.sh PACKAGE.rpm EXPECTED_ARCH}

[[ -s "${rpm_file}" ]]

actual_arch=$(rpm -qp --qf '%{ARCH}' "${rpm_file}")
if [[ "${actual_arch}" != "${expected_arch}" ]]; then
    echo "Wrong RPM architecture: expected ${expected_arch}, got ${actual_arch}" >&2
    exit 1
fi

if rpm -q claude-desktop >/dev/null 2>&1; then
    echo "Refusing to test against an already-installed claude-desktop package." >&2
    exit 1
fi

timeout 600s dnf --setopt=timeout=30 --setopt=retries=2 upgrade --refresh --assumeyes
timeout 600s dnf --setopt=timeout=30 --setopt=retries=2 install --assumeyes coreutils grep

log_file=$(mktemp)
trap 'rm -f "${log_file}"' EXIT

echo "== DNF install transaction (assumeno; no packages will be installed) =="
set +e
timeout 600s dnf --setopt=timeout=30 --setopt=retries=2 install --assumeno "${rpm_file}" 2>&1 | tee "${log_file}"
dnf_status=${PIPESTATUS[0]}
set -e

# DNF commonly returns non-zero when --assumeno declines the final transaction.
# Accept that expected abort only when DNF reached the transaction summary.
if [[ "${dnf_status}" -ne 0 ]] && ! grep -Fqi 'Operation aborted' "${log_file}"; then
    echo "DNF failed before completing dependency resolution (exit ${dnf_status})." >&2
    exit "${dnf_status}"
fi

if ! grep -Eqi 'Transaction Summary|Install[[:space:]]+[0-9]+|Installing:' "${log_file}"; then
    echo "DNF did not produce an install transaction summary." >&2
    exit 1
fi

if ! grep -Fq 'claude-desktop' "${log_file}"; then
    echo "The DNF transaction did not include claude-desktop." >&2
    exit 1
fi

if rpm -q claude-desktop >/dev/null 2>&1; then
    echo "Unexpected: claude-desktop became installed during an assumeno test." >&2
    exit 1
fi

echo "== Install Claude Desktop and run package smoke tests =="
timeout 600s dnf --setopt=timeout=30 --setopt=retries=2 install --assumeyes desktop-file-utils
timeout 600s dnf --setopt=timeout=30 --setopt=retries=2 install --assumeyes "${rpm_file}"

rpm -q claude-desktop
rpm -V claude-desktop

mapfile -t package_files < <(rpm -ql claude-desktop)
if [[ "${#package_files[@]}" -eq 0 ]]; then
    echo "The installed RPM has no registered files." >&2
    exit 1
fi

mapfile -t executables < <(
    for file in "${package_files[@]}"; do
        [[ -f "${file}" && -x "${file}" ]] && printf '%s\n' "${file}"
    done
)
if [[ "${#executables[@]}" -eq 0 ]]; then
    echo "No installed executable was found in the package payload." >&2
    exit 1
fi

mapfile -t desktop_entries < <(
    printf '%s\n' "${package_files[@]}" |
        grep -E '^/usr/share/applications/[^/]+[.]desktop$' || true
)
if [[ "${#desktop_entries[@]}" -eq 0 ]]; then
    echo "No desktop entry was installed under /usr/share/applications." >&2
    exit 1
fi
for desktop_entry in "${desktop_entries[@]}"; do
    desktop-file-validate "${desktop_entry}"
done

echo "== Remove the package after successful installation =="
timeout 600s dnf --setopt=timeout=30 --setopt=retries=2 remove --assumeyes claude-desktop
if rpm -q claude-desktop >/dev/null 2>&1; then
    echo "claude-desktop is still installed after DNF removal." >&2
    exit 1
fi

echo "DNF dependency resolution, installation, package verification, desktop integration, and removal all passed."
