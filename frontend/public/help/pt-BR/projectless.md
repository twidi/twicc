Uma sessão sem projeto começa **sem escolher um projeto**. Use-a para uma pergunta rápida, um teste
ou uma tarefa pontual. O TwiCC agrupa todas essas sessões em **Sessões sem projeto**, no seletor
de projetos no topo da barra lateral e na página inicial.

### Começar uma

Abra o menu **Nova sessão** e escolha **Sessão sem projeto**. Cada escolha começa uma sessão nova e
independente. Na paleta de comandos, **Nova sessão sem projeto** faz o mesmo.

### Seus arquivos

Cada sessão sem projeto tem sua própria pasta de trabalho, vazia no início. Duas sessões sem projeto
não compartilham essa pasta: uma não vê os arquivos da outra. Uma exceção: uma sessão que um agente
cria a partir de uma sessão sem projeto trabalha na mesma pasta dessa sessão.

Uma sessão efêmera sem projeto também trabalha em uma pasta nova. O TwiCC exclui essa pasta e os
arquivos dela quando a execução termina, a menos que outra sessão a use. Coloque o resultado de que
você precisa na resposta final.

### Confiança

Quando você confia em uma sessão, o Claude Code e o Codex carregam a configuração presente nos
arquivos dela (opções, hooks, servidores MCP…) e todos os modos de permissão são permitidos. Caso
contrário, essa configuração é ignorada e os modos sem salvaguardas (**Ignorar permissões**, **YOLO**)
são bloqueados.

- **Configurações → Sessões sem projeto → Confiar nas novas sessões sem projeto** define a confiança de
  cada nova sessão sem projeto. Uma alteração vale para novas sessões e também para uma sessão
  efêmera sem projeto em execução que trabalha em uma pasta nova.
- Para uma sessão existente, abra o menu dela e escolha **Confiança…**.
- Uma sessão que um agente cria a partir de uma sessão sem projeto compartilha a confiança dessa
  sessão.

### Mover uma sessão para um projeto

Quando o trabalho merece um projeto, abra o menu da sessão e escolha **Mover para outro
projeto…** (você também pode criar um novo projeto ali). Se a sessão criou arquivos (código,
notas, resultados…), marque **Copiar os arquivos para o projeto** para levá-los. Você escolhe os
arquivos a copiar, onde eles ficam no projeto e quais arquivos existentes sobrescrever.

### O filtro “Todos os projetos”

Por padrão, a lista da barra lateral do filtro **Todos os projetos** inclui as sessões sem projeto.
Para tirá-las dela, desative **Incluir as sessões sem projeto em “Todos os projetos”** em
**Configurações → Sessões sem projeto**. Essa opção é definida por dispositivo. A pesquisa, a linha
do tempo e a entrada **Sessões sem projeto** sempre as mostram.
