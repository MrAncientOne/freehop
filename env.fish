# fish: source env.fish
set -l rl_root (dirname (status --current-filename))
set rl_root (realpath $rl_root)
if not contains $rl_root/guard/bin $PATH
    set -gx PATH $rl_root/guard/bin $rl_root/tools/vendor/bin $PATH
end
set -gx RL_ROOT $rl_root
