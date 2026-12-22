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

query_providers() {
    timeout 120s dnf -q repoquery --available --whatprovides "$1" --qf '%{name}' 2>/dev/null
}

for requirement in "${requirements[@]}"; do
    [[ "${requirement}" == rpmlib\(* ]] && continue
    if printf '%s\n' "${own_provides[@]}" | grep -Fqx -- "${requirement}"; then
        continue
    fi

    if [[ "${requirement}" == *".so"* ]]; then
        printf '  %-40s -> %s\n' "${requirement}" "ELF capability; checked by DNF install smoke test"
        continue
    fi

    if [[ "${requirement}" == \(*" or "*\) ]]; then
        expression="${requirement:1:${#requirement}-2}"
        found_providers=""
        query_failed=false
        while IFS= read -r alternative; do
            alternative="${alternative#"${alternative%%[![:space:]]*}"}"
            alternative="${alternative%"${alternative##*[![:space:]]}"}"
            [[ -z "${alternative}" ]] && continue
            if providers=$(query_providers "${alternative}"); then
                if [[ -n "${providers//[[:space:]]/}" ]]; then
                    found_providers="${providers}"
                    break
                fi
            else
                query_failed=true
            fi
        done < <(printf '%s\n' "${expression}" | sed 's/[[:space:]]or[[:space:]]/\n/g')
        if [[ -z "${found_providers}" ]]; then
            if [[ "${query_failed}" == true ]]; then
                echo "DNF could not query providers for rich dependency: ${requirement}" >&2
            else
                echo "Unresolved Fedora RPM rich dependency: ${requirement}" >&2
            fi
            exit 1
        fi
        while IFS= read -r provider; do
            [[ -n "${provider}" ]] && printf '  %-40s -> %s\n' "${requirement}" "${provider}"
        done <<< "${found_providers}"
        continue
    fi

    if ! providers=$(query_providers "${requirement}"); then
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
