set -u
S=$(mktemp -d)
# Todo apunta al sandbox: home, configuración de Claude Code, estado de outfitter y caché de npm.
# signalbox y porchlight apuntan a rutas inexistentes, así no se enlaza nada real.
export HOME="$S/home" CLAUDE_CONFIG_DIR="$S/home/.claude" \
  OUTFITTER_HOME="$S/home/.outfitter" OUTFITTER_SKILLS_DIR="$S/home/.claude/skills" \
  OUTFITTER_SIGNALBOX="$S/none" OUTFITTER_PORCHLIGHT="$S/none" \
  npm_config_cache="$S/npm-cache"
mkdir -p "$HOME" "$S/proj"
git -C "$S/proj" init -q
git -C "$S/proj" -c user.name=demo -c user.email=demo@example.invalid commit -q --allow-empty -m init

echo "### 1. Global, solo vista previa";  outfitter install --dry-run
echo "### 2. Instalación global";          outfitter install --yes
echo "### 3. Ajustes del workflow";        outfitter workflow show
echo "### 4. Proyecto, vista previa";      outfitter install --scope workspace --cwd "$S/proj" --dry-run
echo "### 5. Equipar el proyecto";         outfitter install --scope workspace --cwd "$S/proj" --yes
echo "### 6. Doctor del proyecto";         outfitter doctor --scope workspace --cwd "$S/proj"
echo "### 7. Hook de inicio de sesión";    (cd "$S/proj" && outfitter hook session-start </dev/null)
echo "### 8. Purge, debe negarse";         outfitter uninstall --purge --yes
echo "### 9. Quitar del proyecto";         outfitter uninstall --scope workspace --cwd "$S/proj" --yes
echo "### 10. Desinstalar y purgar";       outfitter uninstall --purge --yes
echo "### 11. Qué quedó";                  ls -A "$HOME" "$S/proj"
rm -rf "$S"; echo "sandbox borrado"