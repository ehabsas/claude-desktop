#!/usr/bin/env bash
set -euo pipefail

rpm_file=${1:?Usage: validate-rpm.sh PACKAGE.rpm [EXPECTED_ARCH]}
expected_arch=${2:-}
[[ -s "${rpm_file}" ]]

actual_arch=$(rpm -qp --qf '%{ARCH}' "${rpm_file}")
if [[ -n "${expected_arch}" && "${actual_arch}" != "${expected_arch}" ]]; then
    echo "Wrong RPM architecture: expected ${expected_arch}, got ${actual_arch}" >&2
    exit 1
fi

echo "== RPM metadata =="
rpm -qip "${rpm_file}"
echo
echo "== RPM requirements =="
rpm -qp --requires "${rpm_file}"

mapfile -t own_provides < <(rpm -qp --provides "${rpm_file}")
mapfile -t requirements < <(rpm -qp --requires "${rpm_file}")

for requirement in "${requirements[@]}"; do
    [[ "${requirement}" == rpmlib\(* ]] && continue
    if printf '%s\n' "${own_provides[@]}" | grep -Fqx -- "${requirement}"; then
        continue
    fi
    if ! providers=$(dnf -q repoquery --available --whatprovides "${requirement}" --qf '%{name}' 2>/dev/null); then
        echo "DNF could not query Fedora providers for: ${requirement}" >&2
        exit 1
    fi
    if [[ -z "${providers//[[:space:]]/}" ]]; then
        echo "Unresolved Fedora RPM dependency: ${requirement}" >&2
        exit 1
    fi
    while IFS= read -r provider; do
        [[ -n "${provider}" ]] && printf '  %-40s -> %s\n' "${requirement}" "${provider}"
    done <<< "${providers}"
done

echo "All generated RPM requirements are provided by this RPM or enabled Fedora repositories."
