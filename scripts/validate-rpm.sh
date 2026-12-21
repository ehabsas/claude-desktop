#!/usr/bin/env bash
set -euo pipefail

rpm_file=${1:?Usage: validate-rpm.sh PACKAGE.rpm}
[[ -s "${rpm_file}" ]]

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
    if ! dnf -q repoquery --whatprovides "${requirement}" >/dev/null 2>&1; then
        echo "Unresolved Fedora RPM dependency: ${requirement}" >&2
        exit 1
    fi
done

echo "All generated RPM requirements are provided by this RPM or enabled Fedora repositories."
