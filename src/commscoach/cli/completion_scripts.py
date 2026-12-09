"""Shell completion script templates for bash, zsh and fish."""

from __future__ import annotations

CALLBACK = "__complete"
# Printed alone to ask the shell for its own file-name completion.
FILES_DIRECTIVE = "__commscoach_files__"


def script_for(shell: str, prog: str = "commscoach") -> str:
    """Return the completion script for ``shell``."""
    template = {"bash": _BASH, "zsh": _ZSH, "fish": _FISH}[shell]
    return (
        template.replace("@PROG@", prog)
        .replace("@FUNC@", "_" + prog.replace("-", "_"))
        .replace("@CALLBACK@", CALLBACK)
        .replace("@FILES@", FILES_DIRECTIVE)
    )


_BASH = r"""# bash completion for @PROG@
# Load with: eval "$(@PROG@ completion bash)"
@FUNC@_complete() {
    local cur="${COMP_WORDS[COMP_CWORD]}"
    local IFS=$'\n'
    local -a lines
    lines=($(command @PROG@ @CALLBACK@ -- "${COMP_WORDS[@]:1:COMP_CWORD}" 2>/dev/null))
    if [[ "${lines[0]}" == "@FILES@" ]]; then
        [[ "$cur" == "=" ]] && cur=""
        compopt -o filenames 2>/dev/null
        COMPREPLY=($(compgen -f -- "$cur"))
        return 0
    fi
    COMPREPLY=("${lines[@]%%$'\t'*}")
    # bash splits "--opt=value" at "="; keep the "=" the completion replaces.
    if [[ "$cur" == "=" ]]; then
        COMPREPLY=("${COMPREPLY[@]/#/=}")
    fi
    return 0
}
complete -F @FUNC@_complete @PROG@
"""

_ZSH = r"""#compdef @PROG@
# zsh completion for @PROG@
# Load with: eval "$(@PROG@ completion zsh)" after compinit, or save this
# output as _@PROG@ in a directory on $fpath.
@FUNC@() {
    local -a lines candidates
    local line value
    lines=("${(@f)$(command @PROG@ @CALLBACK@ -- "${(@)words[2,CURRENT]}" 2>/dev/null)}")
    if [[ "${lines[1]}" == "@FILES@" ]]; then
        _files
        return
    fi
    for line in "${lines[@]}"; do
        [[ -z "$line" ]] && continue
        value="${line%%$'\t'*}"
        value="${value//:/\\:}"
        if [[ "$line" == *$'\t'* ]]; then
            candidates+=("${value}:${line#*$'\t'}")
        else
            candidates+=("$value")
        fi
    done
    (( ${#candidates} )) && _describe -t values '@PROG@' candidates
}
if [[ "${funcstack[1]}" == "@FUNC@" ]]; then
    @FUNC@ "$@"
else
    compdef @FUNC@ @PROG@
fi
"""

_FISH = r"""# fish completion for @PROG@
# Load with: @PROG@ completion fish | source
# or save it as ~/.config/fish/completions/@PROG@.fish
function __@PROG@_complete
    set -l words (commandline -opc)
    set -e words[1]
    set -l current (commandline -ct)
    set -l lines (command @PROG@ @CALLBACK@ -- $words $current 2>/dev/null)
    if test "$lines[1]" = "@FILES@"
        __fish_complete_path $current
        return
    end
    printf '%s\n' $lines
end
complete -c @PROG@ -f -a '(__@PROG@_complete)'
"""
