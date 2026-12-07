#!/usr/bin/env bash
set -Eeuo pipefail

main() {
  local launcher name installed_version cli_version resolved shim
  local -a managed_launchers=()
  local -a commands=(safe-repo-export safe-repo-export-version safe-repo-export-migrate)

  if ! command -v pyenv >/dev/null; then
    printf 'ERROR: pyenv is required and must be on PATH.\n' >&2
    return 2
  fi
  pyenv exec python -c 'import sys; sys.exit(sys.version_info < (3, 10))'

  for name in "${commands[@]}"; do
    launcher="$HOME/.local/bin/$name"
    if [[ -L $launcher ]] || { [[ -e $launcher ]] && ! {
      [[ -f $launcher ]] && grep -Fxq '# Managed by safe-repo-export installer' "$launcher"
    }; }; then
      printf 'ERROR: Refusing to remove an unmanaged entry: %s\n' "$launcher" >&2
      return 2
    fi
    if [[ -f $launcher ]]; then
      managed_launchers+=("$launcher")
    fi
  done

  pyenv exec python -m pip --isolated install --upgrade --force-reinstall \
    --no-cache-dir --index-url https://pypi.org/simple safe-repo-export
  pyenv rehash
  installed_version=$(pyenv exec python -c 'from importlib.metadata import version; print(version("safe-repo-export"))')
  cli_version=$(pyenv exec safe-repo-export --version)
  if [[ $installed_version != "$cli_version" ]]; then
    printf 'ERROR: Installed package and pyenv command versions differ.\n' >&2
    return 1
  fi
  pyenv exec safe-repo-export-version --help >/dev/null
  shim="$(pyenv root)/shims/safe-repo-export"
  if [[ ! -x $shim ]]; then
    printf 'ERROR: pyenv shim missing: %s\n' "$shim" >&2
    return 1
  fi

  for launcher in ${managed_launchers[@]+"${managed_launchers[@]}"}; do
    if [[ -L $launcher || ! -f $launcher ]] ||
        ! grep -Fxq '# Managed by safe-repo-export installer' "$launcher"; then
      printf 'ERROR: Entry changed during installation: %s\n' "$launcher" >&2
      return 1
    fi
    rm -- "$launcher"
  done

  hash -r
  resolved=$(command -v safe-repo-export || true)
  if [[ $resolved != "$shim" ]]; then
    printf 'ERROR: PATH selects %s. Put %s ahead of other installations.\n' \
      "${resolved:-no command}" "$(dirname -- "$shim")" >&2
    return 1
  fi
  printf 'Installed safe-repo-export %s via %s\n' "$installed_version" "$resolved"
  printf 'In your current zsh session, run: rehash\n'
}

main "$@"
