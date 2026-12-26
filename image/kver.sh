# Affiche la version du noyau de l'image. Echoue s'il y en a zero ou plusieurs.
noyau_image() {
  local d=(/usr/lib/modules/*/)
  if [[ ${#d[@]} -ne 1 || ! -d "${d[0]}" ]]; then
    echo "ERREUR : un seul noyau attendu dans /usr/lib/modules, trouve : ${d[*]}" >&2
    return 1
  fi
  basename "${d[0]}"
}
