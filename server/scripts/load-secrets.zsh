# Reads secrets.env as data, not as shell code: nothing in a value is expanded or run.
# Source this file, then: load_secrets FILE NAME...
# Sets (without exporting) only the named variables. Handles "export NAME=...", quoted
# values, and a "# comment" after a value (the "#" needs a space before it).
load_secrets() {
  local file=$1 line key val rest quote
  shift
  while IFS= read -r line || [[ -n $line ]]; do
    line="${line%$'\r'}"
    line="${line#"${line%%[![:space:]]*}"}"
    [[ $line == export[[:space:]]* ]] && line="${line#export}" && line="${line#"${line%%[![:space:]]*}"}"
    [[ -z $line || $line == \#* || $line != *=* ]] && continue
    key="${line%%=*}"
    key="${key%"${key##*[![:space:]]}"}"
    (( ${@[(Ie)$key]} )) || continue
    val="${line#*=}"
    val="${val#"${val%%[![:space:]]*}"}"
    quote="${val[1]}"
    rest="${val[2,-1]}"
    if [[ ( $quote == \' || $quote == \" ) && $rest == *"$quote"* ]] &&
       [[ "${rest#*"$quote"}" =~ '^([[:space:]]+#.*|[[:space:]]*)$' ]]; then
      val="${rest%%"$quote"*}"
    else
      [[ $val == \#* ]] && val=""
      val="${val%%[[:space:]]\#*}"
      val="${val%"${val##*[![:space:]]}"}"
    fi
    typeset -g "$key=$val"
  done < "$file"
}
