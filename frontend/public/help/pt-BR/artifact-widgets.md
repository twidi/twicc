Um widget é uma pequena página que mostra uma parte de um artefato HTML
favorito: um indicador de um dashboard, um resumo, um controle. Você e o agente
decidem o que ele mostra. Você o mantém à vista sem abrir o artefato
completo.

**Peça um a um agente.** Por exemplo: "crie um widget para este artefato que
mostre …, atualizando a cada 5 minutos". O agente grava o widget como um
arquivo ao lado do artefato. Um artefato pode ter vários widgets.

O TwiCC nunca atualiza um widget por conta própria: o widget se atualiza sozinho, então diga
com que frequência no seu pedido. Um widget só é executado enquanto a página
dele é exibida.

**Posicione-o.** Os widgets pertencem a artefatos favoritos: primeiro
adicione o artefato aos favoritos. Depois:

- Na **visualização Artefatos**, a página exibida quando nenhum artefato está
  selecionado é o seu **painel de widgets**. Use **Adicionar um widget** para
  posicionar um, e **Editar widgets** para adicionar outros, movê-los,
  redimensioná-los ou removê-los. O painel mostra os widgets dos artefatos
  que a barra lateral lista para o projeto ou o espaço de trabalho atual.
  Clique de novo no artefato aberto na barra lateral para voltar ao painel.
- Em uma página inicial personalizada, escolha **Editar esta página inicial**
  e depois **Adicionar um módulo** → **Widget**. Uma página inicial mostra
  os widgets dela qualquer que seja o escopo do artefato deles.

Cada widget tem um cabeçalho com o nome dele e dois botões: recarregar o
widget e abrir o artefato dele. Se o arquivo do widget sumiu, o widget
informa isso, e o agente pode criá-lo de novo.

**O mesmo acesso que o artefato.** Um widget compartilha os arquivos do
artefato, os dados salvos dele (a pasta `data/`) e as permissões de rede
dele. Um host que você permite ou nega para o artefato fica permitido ou
negado para todos os widgets dele, e vice-versa. Quando um widget pede para
se conectar a um novo host, a caixa de diálogo indica o artefato e o widget.
Um widget nunca recebe mais acesso que o artefato dele.
