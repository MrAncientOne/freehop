# Source this before any session: puts the guard wrappers first on PATH.
# Usage: source env.sh
_rl_root="$(cd "$(dirname "${BASH_SOURCE[0]:-$0}")" && pwd)"
case ":$PATH:" in *":$_rl_root/guard/bin:"*) ;; *) export PATH="$_rl_root/guard/bin:$_rl_root/tools/vendor/bin:$PATH" ;; esac
export RL_ROOT="$_rl_root"
unset _rl_root
