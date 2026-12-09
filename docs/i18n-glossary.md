# Interface translation glossary

This glossary fixes one translation for each recurring TwiCC term. It keeps
the catalogs consistent across translation updates. The catalogs are the
`frontend/src/i18n/locales/*.json` files. The same terms apply to
the translated help and tip Markdown bodies.

## How to use it

- Read this file before you translate or review any interface text.
- Use the listed word every time the English term has the listed meaning.
- The glossary works per concept, not per word. A word that is listed as
  "avoid" for one English term can still be right for another term.
- Add a row when you introduce a recurring domain term. A term is recurring
  when it appears in several messages. Fill the cells for every supported language.
- When you change a row, update the catalogs and the help and tip bodies in
  the same change.
- Do not use this file for generic words (name, title, open, close,
  create, copy, save, send). Translate them in context.
- The English column shows the lowercase source form. Plural forms appear in
  the notes only when they are irregular or when the plural rule matters.
- Register per language: fr uses "vous", es uses "tú", de uses "du", pt-BR uses "você", ko uses the formal polite style (합니다체 for sentences; 하십시오 for instructions).
- Keep identifiers, API field names, command names and keyboard chords in
  English. Examples are `provider`, `peer`, `/goal` and `origin.panel`.

See [Internationalization](internationalization.md) for the catalog rules.

## Core objects

| English | Meaning in TwiCC | fr | es | de | pt-BR | ko | Avoid / notes |
| --- | --- | --- | --- | --- | --- | --- | --- |
| session | A conversation thread with an agent, tracked by TwiCC | session | sesión | Sitzung | sessão | 세션 | Do not use "conversation" for the object. de: never keep the English word "Session" in prose. ko: Never "대화" for the object. |
| draft | A new session or a set of answers that is not sent yet | brouillon | borrador | Entwurf | rascunho | 초안 | - |
| parent / child (session) | Sessions linked in a session tree (orchestration) | parent / enfant | padre / hijo | übergeordnet / untergeordnet | pai / filho | 상위 / 하위 | pt-BR: use "pai" for every parent (session, directory, element, project, scope); avoid "superior". "nível superior" (level) is another concept. ko: "상위 세션" / "하위 세션" for session trees. "부모" is for Git commits and DOM elements. |
| message | Text that a user, an agent or a peer sends | message | mensaje | Nachricht | mensagem | 메시지 | Avoid de "Meldung". Avoid es and pt-BR "aviso" (it names a toast or an alert). |
| conversation | The flow of messages inside a session | conversation | conversación | Unterhaltung | conversa | 대화 | Do not use for the session object. |
| chat | The Chat tab of a session | chat | chat | Chat | chat | 채팅 | - |
| assistant | The agent side of a conversation (assistant message) | assistant | asistente | Assistent | assistente | 어시스턴트 | Do not use for "agent". |
| turn | One cycle of agent work after a user message | tour | turno | Durchgang | turno | 턴 | de compound: Nachrichtendurchgang. Avoid de "Runde" and "Turn". fr: zero and one take the singular. ko: Loanword. Avoid "차례", "회차". |
| project | A registered directory with its own defaults | projet | proyecto | Projekt | projeto | 프로젝트 | - |
| projectless | The special project of sessions that run in their own folder, outside any project | Hors projet | Sin proyecto | Ohne Projekt | Sem projeto | 프로젝트 없는 세션 | Sidebar entry (plural): Projectless sessions = Sessions hors projet, Sesiones sin proyecto, Sitzungen ohne Projekt, Sessões sem projeto. The directory name and the path prefix `projectless/` stay in English. ko: Sidebar entry and label: "프로젝트 없는 세션" (no separate plural). |
| workspace | A named group of projects | espace de travail | espacio de trabajo | Arbeitsbereich | espaço de trabalho | 워크스페이스 | Do not keep "workspace" in prose. Avoid pt-BR "área de trabalho". ko: Avoid "작업 공간". |
| home | One arrangement of modules shown on the home page; the user switches between several | accueil | inicio | Startseite | página inicial | 홈 | fr: "accueil" (pl. "accueils"); "page d'accueil" names the page itself. es: "inicio" (pl. "inicios"). de: "Startseite" (pl. "Startseiten"). pt-BR: "página inicial" (pl. "páginas iniciais"). ko: No plural. "홈 페이지" names the page itself. |
| module (home) | One block of a home (projects, timeline, statistics…) | module | módulo | Modul | módulo | 모듈 | Not a code module: only the blocks of a home. |
| worktree | A Git worktree that TwiCC creates for a project | worktree | worktree | Worktree | worktree | 워크트리 | Keep the English word in all languages. Plural: worktrees. Do not translate. ko: Hangul loanword, like "커밋" and "브랜치". Do not keep "worktree" or "Worktree" in prose. Code spans such as `git worktree add` stay verbatim. |
| provider | An AI backend that TwiCC drives (Claude Code, Codex) | fournisseur | proveedor | Anbieter | provedor | 공급자 | Keep `provider` only as a literal API field name. Avoid pt-BR "fornecedor". ko: Avoid "제공자", "프로바이더". |
| agent | The AI that works in a session | agent | agente | Agent | agente | 에이전트 | de plural: Agenten. |
| subagent | An agent that another agent starts | sous-agent | subagente | Subagent | subagente | 서브에이전트 | de plural: Subagenten. Avoid de "Unteragent". ko: Avoid "하위 에이전트" ("하위" is for child sessions). |
| model | The AI model of a session | modèle | modelo | Modell | modelo | 모델 | - |
| effort | The reasoning effort setting of a model | effort | esfuerzo | Aufwand | esforço | 추론 강도 | Keep the fr word "effort". ko: "낮은 추론 강도", "최대 추론 강도". Not the loanword "에포트". |
| thinking | The extended thinking setting and its content block | réflexion | razonamiento | Thinking | raciocínio | 사고 | de: "Thinking" for the setting, the block header and the content; avoid "Denkvorgang" and "Denkinhalt". Progress verb: fr "réfléchit", es "razonando", de "denkt nach", pt-BR "pensando". ko: Setting, block header and content. |
| goal | The objective that an agent works toward (`/goal`) | objectif | objetivo | Ziel | objetivo | 목표 | Keep the command text `goal` in English. Avoid es and pt-BR "meta" (it is also the Meta key) and fr "but". |
| plan | The plan document that an agent proposes | plan | plan | Plan | plano | 계획 | es and pt-BR use the same word as the subscription plan. Context tells them apart. ko: Same word as the subscription plan in most contexts; context tells them apart. |
| plan mode | The permission mode in which the agent only plans | mode plan | modo plan | Plan-Modus | modo de planejamento | 계획 모드 | Use "planejamento" only in the mode name. |
| subscription plan | The paid plan of a provider account | forfait | plan | Tarif | plano | 요금제 | es and pt-BR use the same word as the agent plan (context tells them apart). Avoid de "Plan" for this meaning. ko: Avoid "플랜" and "구독". |
| fast mode | Faster generation, billed on extra usage credits | mode rapide | modo rápido | Fast-Modus | modo rápido | 빠른 모드 | - |
| mode | A named working state (permission, plan, fast) | mode | modo | Modus | modo | 모드 | - |

## Agent control and approvals

| English | Meaning in TwiCC | fr | es | de | pt-BR | ko | Avoid / notes |
| --- | --- | --- | --- | --- | --- | --- | --- |
| permission | Access that a tool or an agent needs | autorisation | permiso | Berechtigung | permissão | 권한 | - |
| permission mode | The setting that controls tool permissions | mode d'autorisation | modo de permisos | Berechtigungsmodus | modo de permissão | 권한 모드 | - |
| allow | Let a tool, host or request through | autoriser | permitir | erlauben | permitir | 허용 | de: "Erlaubnisregel" (allow rule) and "Erlaubnisliste" (allow list) are the allow terms; "Berechtigungsregel" is the generic permission rule. |
| deny | Block a tool, host or request | refuser | denegar | ablehnen | negar | 거부 | fr: same word as refuse. de: "ablehnen" is also refuse and reject; the object tells them apart; avoid "verweigern". pt-BR: "negar"; reserve "recusar" for refuse. ko: Same word as reject. Avoid "금지". |
| approval / approve | The user accepts a tool call or a request | approbation / approuver | aprobación / aprobar | Genehmigung / genehmigen | aprovação / aprovar | 승인 / 승인하다 | Only for a tool call or a request. Never for the trust decision on a project or a session (see trust). ko: Only for a tool call or a request, never for trust. |
| trust | The human decision that a project or a session is safe | confiance (faire confiance) | confianza (confiar) | Vertrauen (vertrauen) | confiança (confiar) | 신뢰 | fr: noun "confiance", verb "faire confiance" ("Faire confiance" / "Ne pas faire confiance"). Never "approuver" in any language: no approve verb (approuver, aprobar, genehmigen, freigeben, aprovar) for trust. ko: Never "승인" for trust. |
| trusted | State of a project or a session that the user trusts | de confiance | de confianza | vertrauenswürdig | confiável | 신뢰함 | fr: "de confiance" ("un projet de confiance"); never "approuvé". ko: "신뢰하는 프로젝트". |
| untrusted | State of a project or a session that the user does not trust | sans confiance | sin confianza | nicht vertrauenswürdig | não confiável | 신뢰하지 않음 | fr: "sans confiance" ("projet sans confiance"), or rephrase with "vous ne faites pas confiance à …". Avoid "non approuvé", "non fiable" and "non de confiance". es: "sin confianza"; avoid "no confiable". ko: "신뢰하지 않는 프로젝트". |
| question | A question that the agent asks the user | question | pregunta | Frage | pergunta | 질문 | - |
| answer / response | The reply to a question or a prompt | réponse | respuesta | Antwort | resposta | 답변 | - |
| request (human) | An ask to a person: pairing, MCP connection, approval | demande | solicitud | Anfrage | solicitação | 요청 | fr: "demande"; avoid "requête" for peer, MCP and permission requests. pt-BR: avoid "pedido". ko: Same word as request (network). Avoid "신청". |
| request (network) | An HTTP or API call | requête | solicitud | Anfrage | solicitação | 요청 | fr: "requête" for HTTP and API calls, including text-to-speech calls; avoid "demande". |
| pending | Waiting for a decision or an answer | en attente | pendiente | ausstehend | pendente | 대기 중 | de: "ausstehend"; avoid "offen" for pending requests. |
| refuse | Decline a peer message or a request, or block a request | refuser | rechazar | ablehnen | recusar | 거절 | es and de use the same word for refuse and reject. Tell them apart by the object: the user refuses a message or request; a remote instance or the server rejects. pt-BR: reserve "recusar" for refuse. ko: Avoid "거부" for a message or a request that the user refuses. |
| reject | A remote instance or the server turns something down | rejeter | rechazar | ablehnen | rejeitar | 거부 | Same word as refuse in es and de. See the refuse row. pt-BR: "rejeitar", not "recusar". ko: same word as deny. Avoid "거절" (it is refuse). |
| steer | Redirect a running agent with a new message | orienter | dirigir | steuern | orientar | 방향 전환 | ko: "방향 전환에 실패했습니다". Not "조종". |
| interrupt | Stop the current turn but keep the agent | interrompre | interrumpir | unterbrechen | interromper | 중단 | Reserve the verb for interrupt. Do not use it for stop. ko: Reserve for interrupt. Also used in "지원 중단" (deprecated): a different concept. |
| stop | Stop the agent or the process | arrêter | detener | stoppen | parar | 정지 | pt-BR: reserve "interromper" for interrupt. de: reserve "beenden" for kill and for finishing work; use "stoppen" for every stop, including stopping speech or a selection. ko: "정지" for an agent, a process, a session, a turn, a workflow or a task. "중지" for media and transfers (reading aloud, upload, audio stream). "일시 중지" is pause. |
| kill | Force-stop a process or a background shell | tuer | terminar | beenden | encerrar | 강제 종료 | fr: "tuer"; reserve "interrompre" for interrupt. es "terminar", pt-BR "encerrar" and de "beenden" also mean finish or close; the object tells them apart. Force-kill labels: fr "forcer l'arrêt", es "forzar cierre", de "Beenden erzwingen", pt-BR "forçar encerramento". |

## Peers (cross-instance messaging)

| English | Meaning in TwiCC | fr | es | de | pt-BR | ko | Avoid / notes |
| --- | --- | --- | --- | --- | --- | --- | --- |
| peer | Another TwiCC instance that the user has approved | pair | par | Peer | instância parceira | 피어 | Plural: pairs / pares / Peers / instâncias parceiras. Keep `peer` only as an API field name. ko: No plural marker. |
| peer messaging | Messages between two TwiCC instances | messagerie entre pairs | mensajería entre pares | Peer-Messaging | mensagens entre instâncias parceiras | 피어 메시징 | - |
| pairing | The steps that link two instances | appairage (s'appairer) | emparejamiento (emparejarse) | Kopplung (koppeln) | pareamento (parear) | 페어링 | pt-BR: "pareamento / parear", so that "conexão" keeps the meaning of connection; avoid "parceria", "conectar". fr: "appairer"; avoid "associer". ko: "페어링을 수락함". Avoid "연결". |
| relationship | The link between two peers | relation | relación | Beziehung | conexão | 관계 | pt-BR: "conexão" is also the word for connection (see connection). ko: "피어 관계". |
| broken (peer relationship) | State of a relationship that no longer works and needs a reconnection | rompu(e) | roto(a) | defekt | com falha | 끊김 | The peers manager state and the timeline rows use the same word. fr and es agree with the noun: "rompu" / "roto" for the peer state, "relation … rompue" / "relación … rota" in the timeline. Avoid de "unterbrochen" and pt-BR "interrompida" (they read as interrupt). ko: "관계가 끊어짐". Avoid "중단됨" (it reads as interrupt). |
| connection | A network connection (peer, MCP, server) | connexion | conexión | Verbindung | conexão | 연결 | pt-BR: "conexão" is also the target for relationship (see pairing and relationship). |
| reconnect | Connect again after a loss or a revoke | reconnecter | reconectar | neu verbinden | reconectar | 다시 연결 | - |
| revoke | Cancel the access of a peer or an MCP client | révoquer | revocar | widerrufen | revogar | 해지 | - |
| instance | One running TwiCC installation | instance | instancia | Instanz | instância | 인스턴스 | - |
| remote | On another instance or machine | distant(e) | remoto(a) | Remote | remoto(a) | 원격 | de: compounds such as "Remote-Instanz". |
| inbox | The list of incoming peer messages | boîte de réception | bandeja de entrada | Posteingang | caixa de entrada | 받은편지함 | ko: "피어 받은편지함". |
| verification code | The code that confirms a pairing or an MCP connection | code de vérification | código de verificación | Verifizierungscode | código de verificação | 인증 코드 | - |
| code verification | The check that a verification code matches | vérification du code | verificación del código | Code-Verifizierung | verificação do código | 코드 인증 | Process, not the code itself. |
| credentials | Secrets that a peer exchanges | identifiants | credenciales | Zugangsdaten | credenciais | 자격 증명 | - |
| claimed name | A name that another instance or a client announces about itself, not verified | nom déclaré | nombre declarado | angegebener Name | nome declarado | 주장된 이름 | Avoid fr "nom annoncé". |

## Files, content and tools

| English | Meaning in TwiCC | fr | es | de | pt-BR | ko | Avoid / notes |
| --- | --- | --- | --- | --- | --- | --- | --- |
| artifact | A viewable file that an agent produces | artefact | artefacto | Artefakt | artefato | 아티팩트 | ko: Avoid "산출물". |
| bookmark | The saved state of an artifact | favori | favorito | Lesezeichen | favorito | 북마크 | Avoid fr "signet", es and pt-BR "marcador" (es "marcador" is the word for placeholder). ko: Avoid "즐겨찾기". |
| attachment | A file that is attached to a message | pièce jointe | adjunto | Anhang | anexo | 첨부 파일 | de plural: Anhänge. |
| attach (a file) | Add a file to a message | joindre | adjuntar | anhängen | anexar | 첨부 | es, de and pt-BR use the same verb for files and terminals. The object tells them apart. |
| attach (a terminal) | Connect a terminal from another session | attacher | adjuntar | anhängen | anexar | 첨부 | ko: not in the catalog yet. Decide at first use; default is the Hangul loanword or the kept English word, like the other developer terms. fr: use "rattacher" for a project or a session tree. es, de and pt-BR: same verb as for files. ko: Use the catalog wording for terminals; check context. ko: same verb as for files, like es, de and pt-BR. "detach" is "분리". |
| directory | A directory on disk (English "directory") | répertoire | directorio | Verzeichnis | diretório | 디렉터리 | Use the folder word only where English says "folder" (see folder). ko: Avoid "디렉토리". |
| folder | The word "folder" in English text | dossier | carpeta | Ordner | pasta | 폴더 | Use only where the English says "folder". |
| path | A file or directory path | chemin | ruta | Pfad | caminho | 경로 | - |
| diff | The difference between two file versions | diff | diff | Diff | diff | diff | Keep the English word. ko: Kept in lowercase in prose; "Diff" at the start of a label. One catalog entry uses "Diffs" as a label: keep it "Diff" (no plural). |
| branch | A Git branch | branche | rama | Branch | branch | 브랜치 | Keep the English word in de and pt-BR. fr and es use the official Git word ("branche", "rama"). See Technical terms. ko: "브랜치". |
| repository | A Git repository | dépôt | repositorio | Repository | repositório | 저장소 | - |
| snapshot | A frozen copy of an artifact, as opposed to live | instantané | instantánea | Snapshot | snapshot | 스냅샷 | Keep the value `snapshot` in English in API messages. ko: The value `snapshot` stays in English in API messages. |
| group | A named group of snippets, combos or projects | groupe | grupo | Gruppe | grupo | 그룹 | - |
| link | A URL link, such as a share link | lien | enlace | Link | link | 링크 | - |
| upload | Send a file to TwiCC | téléversement (téléverser) | subida (subir) | Upload (hochladen) | upload (enviar) | 업로드 | Avoid fr "téléchargement" (it means download). pt-BR: noun "upload", not "envio"; the verb "enviar" is also the generic "send". |
| snippet | A saved text block that the user inserts | snippet | snippet | Snippet | snippet | 스니펫 | Keep the English word. Avoid "extrait", "fragmento", "Textbaustein", "trecho". ko: Avoid "조각". |
| combo | A saved key sequence for the terminal | combo | combo | Kombination | combinação | 조합 | de: "Kombination"; avoid "Combo". |
| insert | Put a snippet or a placeholder into the composer | insérer | insertar | einfügen | inserir | 삽입 | - |
| placeholder | A variable that is resolved when a snippet is inserted | variable | marcador | Platzhalter | placeholder | {placeholder} (kept) | es: "marcador" is the placeholder word; it is not used for bookmark. ko: Always the literal `{placeholder}` token in messages. In prose, "자리 표시자". |
| comment | A comment on a selection or on code | commentaire | comentario | Kommentar | comentário | 댓글 | ko: Avoid "코멘트". |
| preview | A rendered view of a file or an artifact | aperçu (prévisualiser) | vista previa | Vorschau | prévia | 미리보기 | pt-BR: "prévia"; verb "pré-visualizar"; avoid "visualização". |
| view | A view or display mode of a screen | vue | vista | Ansicht | visualização | 보기 | - |
| summary | A short text that summarizes a session | résumé | resumen | Zusammenfassung | resumo | 요약 | - |
| timeline | The ordered list of events of a session | chronologie | cronología | Zeitachse | linha do tempo | 타임라인 | de: "Zeitachse"; avoid "Zeitleiste". es: avoid "línea de tiempo". |
| compact | Compact view; compact a conversation context | compact (compacter) | compacto (compactar) | kompakt (komprimieren) | compacto (compactar) | 간략 보기 (간략히) | de: "komprimieren" for the context action; avoid "verdichten". ko: Compact context action: use the catalog wording. |
| companion | The TwiCC companion script on a dev page | compagnon | Companion | Companion | Companion | 컴패니언 | fr translates it; es, de and pt-BR keep the English word. |
| telemetry | Anonymous usage telemetry | télémétrie | telemetría | Telemetrie | telemetria | 텔레메트리 | - |
| score | The model score shown beside effort | score | puntuación | Score | pontuação | 점수 | - |
| history | The past messages or usage of a scope | historique | historial | Verlauf | histórico | 기록 | - |
| context | The context window of a model | contexte | contexto | Kontext | contexto | 컨텍스트 | - |
| prompt | The text that the user sends to start work | prompt | prompt | Prompt | prompt | 프롬프트 | Keep the English word. |
| tool | A tool that an agent calls | outil | herramienta | Tool | ferramenta | 도구 | Avoid de "Werkzeug". |
| command | A slash command or a command-palette entry | commande | comando | Befehl | comando | 명령 | - |
| workflow | A multi-phase automated run | workflow | flujo de trabajo | Workflow | workflow | 워크플로 | The English product word stays in fr, de and pt-BR. ko: No final "우". |
| script | A script run by TwiCC: a text-to-speech script, or the companion script added to a dev page | script | script | Skript | script | 스크립트 | de: always "Skript", never "Script". |

## Processes and tools in a session

| English | Meaning in TwiCC | fr | es | de | pt-BR | ko | Avoid / notes |
| --- | --- | --- | --- | --- | --- | --- | --- |
| process | The operating-system process of a provider | processus | proceso | Prozess | processo | 프로세스 | - |
| terminal | A terminal tab in a session | terminal | terminal | Terminal | terminal | 터미널 | Avoid "console", "consola", "Konsole". |
| browser | The Browser tab (embedded page) | navigateur | navegador | Browser | navegador | 브라우저 | de keeps "Browser". Keep `browser` only in literal CLI flags. |
| background shell | A shell command that runs in the background | shell en arrière-plan | shell en segundo plano | Shell im Hintergrund | shell em segundo plano | 백그라운드 셸 | fr: avoid "tâche" for a shell. |
| cron job | A scheduled job of a session | cron | cron | Cron-Job | cron job | cron 작업 | Keep the word "cron" in every language. fr and es plural: "crons". Avoid es "tarea programada". ko: Keep "cron". |
| task | An item of the agent's task list (Tasks tab) | tâche | tarea | Aufgabe | tarefa | 작업 | - |

## Layout and interface

| English | Meaning in TwiCC | fr | es | de | pt-BR | ko | Avoid / notes |
| --- | --- | --- | --- | --- | --- | --- | --- |
| pane | An area of the session layout (the chat or a docked tool panel) | panneau | panel | Bereich | painel | 페인 | fr: always "panneau", never "volet". de: "Bereich" is also part of "Arbeitsbereich" (workspace) and "Geltungsbereich" (scope); context tells them apart. ko: Same word for pane and panel in the catalog is not wanted: pane is "페인", panel is "패널". |
| panel | A tool view (Git, Files, Settings) | panneau | panel | Bereich | painel | 패널 | Same word as pane in every language. de: same word as pane; context tells them apart. |
| dock | Fix a panel into a pane | ancrer (ancré) | acoplar (acoplado) | andocken (angedockt) | encaixar (encaixado) | 도킹 | pt-BR: avoid "organizar" and "fixar" (pin). ko: "도킹된 패널". |
| gutter | The edge strip that holds minimized panels | gouttière | margen | Randleiste | margem | 거터 | es "margen" and pt-BR "margem" can read as "margin"; no clearly better word exists. fr: "gouttière" is rare in UI French; keep it. de: "Randleiste", not bare "Leiste". es: avoid "borde". |
| layout | A saved arrangement of panes | disposition | layout | Layout | layout | 레이아웃 | Avoid fr "mise en page". es keeps the English word because "diseño" also means design. fr keeps "disposition" (no ambiguity, the VS Code fr word). ko: "배치" is a verb or noun for placing something, not for the layout. |
| tab | A tab in a tab bar | onglet | pestaña | Tab | aba | 탭 | Avoid de "Registerkarte", "Reiter". Avoid pt-BR "guia". |
| sidebar | The session list on the side | barre latérale | barra lateral | Seitenleiste | barra lateral | 사이드바 | - |
| display (noun, section label) | A settings or command section about how things appear (not the view-mode concept) | affichage | visualización | Anzeige | exibição | 표시 | pt-BR: "Exibição", "Exibição de horário"; keep "visualização" for view. |
| shortcut | A keyboard shortcut | raccourci | atajo | Tastenkürzel | atalho | 단축키 | - |
| window | A quota window or a context window | fenêtre | ventana | Fenster | janela | 창 | pt-BR: "janela" is right here; it is not the word for a dialog. ko: "창" (context window, quota window). Avoid "윈도" and "윈도우". |
| dialog | A modal window | boîte de dialogue | cuadro de diálogo | Dialog | diálogo | 대화상자 | pt-BR: avoid "janela" for a dialog. |
| toast | A short in-app message | notification dans l'application | aviso | Hinweis | aviso | 토스트 | fr: the toast shares the word "notification". |
| composer | The message input area of a session | zone de saisie | campo de mensaje | Eingabefeld | campo de mensagem | 입력창 | es: "campo de mensaje"; avoid "editor de mensajes" and "cuadro de redacción". |
| notification | An alert outside the page (system, push) | notification | notificación | Benachrichtigung | notificação | 알림 | Avoid de "Mitteilung". |

## Actions

| English | Meaning in TwiCC | fr | es | de | pt-BR | ko | Avoid / notes |
| --- | --- | --- | --- | --- | --- | --- | --- |
| archive / unarchive | Move an item out of the active lists | archiver / désarchiver | archivar / desarchivar | archivieren / dearchivieren | arquivar / desarquivar | 보관 / 보관 해제 | - |
| pin | Mark a session as pinned | épingler | fijar | anheften | fixar | 고정 | - |
| mute | Silence the notifications of a session | mettre en sourdine | silenciar | stummschalten | silenciar | 음소거 | - |
| hide | Remove an item from the lists without deleting it | masquer | ocultar | ausblenden | ocultar | 숨기기 | fr: dot-prefixed files and directories use "cachés". |
| share | Create a public link (verb) | partager | compartir | teilen | compartilhar | 공유 | - |
| sharing / share (noun) | The sharing feature, a share link or a share host | partage | compartir (compartido) | Freigabe | compartilhamento | 공유 | de: "Freigabe" for the noun, "teilen" for the verb. |
| dismiss | Close a hint or alert without acting | ignorer | descartar | schließen | dispensar | 닫기 | de: "schließen"; "verwerfen" is for discard and "ausblenden" for hide. es: same word as discard; context tells them apart. |
| discard | Throw away unsaved work | abandonner | descartar | verwerfen | descartar | 버리기 | es: same word as dismiss. de: "verwerfen" is for discard; dismiss targets "schließen". |
| delete | Destroy an item permanently | supprimer | eliminar | löschen | excluir | 삭제 | fr: "supprimer" is for delete only. Use "retirer" for remove. |
| remove | Take an item out of a list or a group; the item itself survives | retirer | quitar | entfernen | remover | 제거 | Delete vs remove: delete destroys the item, remove only detaches it. fr: avoid "supprimer" for remove. de: avoid "löschen" for remove. ko: Delete vs remove: "삭제" destroys, "제거" detaches. |
| restart | Start a process again | redémarrer | reiniciar | neu starten | reiniciar | 다시 시작 | es: do not use "reiniciar" for reset. ko: "다시 시작" for the verb and the action label. "재시작" is accepted as a noun ("재시작 시간 초과"). |
| reset | Return to defaults | réinitialiser | restablecer | zurücksetzen | redefinir | 초기화 | pt-BR: avoid "restaurar" (restore). es: avoid "reiniciar" (restart). |
| refresh | Fetch current data again | actualiser | actualizar | aktualisieren | atualizar | 새로 고침 | de: "aktualisieren"; use "neu laden" for reload only (also for "force refresh" wording that means a reload). ko: With a space. |
| reload | Load the page or the data again | recharger | recargar | neu laden | recarregar | 다시 로드 | - |
| update | Change to a newer version or newer data | mettre à jour | actualizar | aktualisieren | atualizar | 업데이트 | es, de and pt-BR use the same verb as for refresh. The object tells them apart. |
| retry | Try an action again | réessayer | reintentar | erneut versuchen | tentar novamente | 다시 시도 | ko: "다시 시도". "재시도" only in a counter ("재시도 {attempt}/{max}"). |
| rename | Change a name | renommer | renombrar | umbenennen | renomear | 이름 변경 | - |
| switch | Move to another tab, view, mode or provider | basculer | cambiar | wechseln | mudar (para) | 전환 | fr: "basculer"; avoid "passer" and "changer". pt-BR: use "mudar (para)" for every switch; reserve "alternar" for toggle. |
| toggle | Turn something on or off | afficher/masquer, activer/désactiver | alternar | umschalten | alternar | 켜기/끄기 (전환) | fr: avoid "basculer" for toggle. ko: "켜기/끄기" for a switch, "전환" for a mode or view. Do not mix them for the same label. |
| search | Look for text | rechercher | buscar | suchen | pesquisar | 검색 | pt-BR: avoid "buscar". |
| show | Make an item visible | afficher | mostrar | anzeigen | mostrar | 표시 | pt-BR: avoid "exibir". |

## States

| English | Meaning in TwiCC | fr | es | de | pt-BR | ko | Avoid / notes |
| --- | --- | --- | --- | --- | --- | --- | --- |
| enabled / disabled | A feature is on or off | activé / désactivé | activado / desactivado | aktiviert / deaktiviert | ativado / desativado | 사용 / 비활성 | es: "activado"; avoid "habilitado", "deshabilitado", "desabilitado". ko: "사용" / "비활성". "비활성" for a provider or feature state. |
| unread | A session with news since the last visit | non lu | no leído | ungelesen | não lida | 읽지 않음 | pt-BR: agree with the noun (session is feminine). |
| scope | The level at which a value applies | portée | ámbito | Geltungsbereich | escopo | 범위 | de: "Geltungsbereich" contains "Bereich" (see pane). |

## Settings, usage and network

| English | Meaning in TwiCC | fr | es | de | pt-BR | ko | Avoid / notes |
| --- | --- | --- | --- | --- | --- | --- | --- |
| settings | The settings of the app, a provider or an agent | paramètres | configuración | Einstellungen | configurações | 설정 | Avoid fr "réglages" and es "ajustes". Presets keep their own word (see preset). ko: Avoid "구성" for settings. "구성" is used for "configure". |
| agent settings | The per-session agent options (model, effort, permission) | paramètres de l'agent | configuración del agente | Agent-Einstellungen | configurações do agente | 에이전트 설정 | - |
| preset | A saved set of agent settings | préréglage | ajuste predefinido | Preset | predefinição | 프리셋 | es: "ajuste predefinido" for presets, while settings use "configuración". fr: "préréglage". |
| quota | A usage limit of a provider | quota | cuota | Kontingent | cota | 할당량 | - |
| usage | How much of a provider is consumed | utilisation | uso | Nutzung | uso | 사용량 | de: "Nutzung" for usage. "Verbrauchsrate" is the burn rate and "verbrauchen" is fine for consuming credits; avoid "Verbrauch" as the noun for usage. |
| burn rate | How fast a quota is consumed | rythme de consommation | tasa de consumo | Verbrauchsrate | taxa de consumo | 소모 속도 | es: avoid "ritmo de consumo". |
| quota wake-up | A scheduled start of a quota window | réveil du quota | reactivación | Aufwecken | início antecipado | 할당량 깨우기 | es: avoid "despertador". pt-BR: avoid "retomada". |
| extra usage | Usage billed beyond the plan quota | utilisation supplémentaire | uso adicional | Zusatznutzung | uso extra | 추가 사용량 | es: avoid "uso extra". pt-BR keeps "uso extra". |
| cost | The money cost of a session | coût | costo | Kosten | custo | 비용 | - |
| token (auth) | An access token for authentication. Same word as the LLM token | token | token | Token | token | 토큰 | Keep the English word for both senses. Avoid fr "jeton". |
| password | A password | mot de passe | contraseña | Passwort | senha | 비밀번호 | - |
| credits | A balance of provider credits | crédits | créditos | Guthaben | créditos | 크레딧 | - |
| host | A host that serves shares or artifacts | hôte | host | Host | host | 호스트 | fr: "hôte" is the standard French IT word. Use it everywhere, including backend messages. ko: "호스트". `{host}` is a placeholder. |
| hostname | The name of a host | nom d'hôte | nombre de host | Hostname | hostname | 호스트 이름 | - |
| address | The URL or network address of an instance | adresse | dirección | Adresse | endereço | 주소 | - |
| origin | The scheme, host and port of a URL (HTTP origin); also the source of an upload | origine | origen | Origin | origem | 오리진 | de: "Origin"; avoid "Ursprung". ko: "오리진" for the HTTP origin. The API field `origin` stays verbatim in backend messages. |
| MCP | The Model Context Protocol and its clients | MCP | MCP | MCP | MCP | MCP | Keep the English abbreviation. |
| commit | A Git commit | commit | commit | Commit | commit | 커밋 | Keep the English word. Verb: see Technical terms. Avoid fr "valider" and es and pt-BR "confirmar" (they mean confirm). |
| viewer / visitor | A person who opens a shared link | visiteur | visitante | Betrachter | visitante | 방문자 | - |
| clipboard | The system clipboard | presse-papiers | portapapeles | Zwischenablage | área de transferência | 클립보드 | - |
| text-to-speech | The speech output feature | synthèse vocale | texto a voz | Sprachausgabe | leitura em voz alta | 음성 읽기 | pt-BR: avoid "conversão de texto em fala". |
| read aloud | Speak a message | lire à voix haute | leer en voz alta | vorlesen | ler em voz alta | 소리 내어 읽기 | - |
| orchestration | Sessions that spawn and manage other sessions | orchestration | orquestación | Orchestrierung | orquestração | 오케스트레이션 | - |


## Technical terms

The users of TwiCC are developers. Developers say many technical words in
English, whatever their language. The interface must not rename the words
that they use every day. It must still be clear for a reader who does not
know the term.

### Rules

- **Default:** keep an English technical term when developers say it in English
  (commit, diff, prompt, token, shell). Keep it in the interface, the help and
  the tips.
- **Translate** a term when it is an interface concept or a common word with a
  natural, unambiguous word in the language (file, path, tab, clipboard, query).
- **Translate** a term when the kept word would clash with another word of the
  language. Example: fr "stage" means internship, so fr uses "indexer".
- **Official convention:** when a language has a strong official convention (Git
  localization, the VS Code language pack), a row can differ between languages.
  The notes column gives the reason. These differences are intentional.
- **Marker:** `(kept)` in a language cell means the English word stays verbatim
  in that language. A cell without the marker holds a translation, or a word
  that is spelled the same way in the language. Rows in the other sections do
  not use the marker. Their notes say "Keep the English word".
- **Kept terms stay verbatim.** Do not put them in quotes or italics. Do not
  respell them. Do not add a gloss in brackets.
- **Case:** ko has no case: kept terms keep the case of the English source in a label (CLI, HEAD) and lowercase elsewhere (diff, payload). Otherwise a kept term is lowercase in running text and capitalized at the
  start of a label. de capitalizes every noun, so "Commit", "Branch", "Diff".
  Acronyms and product names keep their form: CLI, MCP, API, OAuth, HEAD, JSON,
  WebSocket, tmux (lowercase).
- **Code spans** stay verbatim: `git log`, `git restore --staged`, `/goal`,
  `bypassPermissions`. Keep key chords in English: `Alt+Shift+B`, never fr
  "Alt+Maj+B".
- **Example paths** stay verbatim in every language: `/path/to/tmux.conf`.
- **Plural:**
  - fr: add "s" (commits, diffs, worktrees). No English irregular plural.
  - es: "s" after a vowel, "es" after a consonant (commits, tags, hashes, regexes, stashes).
  - de: use the forms in the notes (Commits, Branches, Tags, Diffs, Hashes,
    Prompts, Tokens, Proxys, Agenten). Do not invent others.
  - pt-BR: add "s" after the article (os commits, os branches, as tags).
  - ko: no plural. Use one form ("커밋 3개"). Never add "들" to a kept term.
- **Gender of kept terms:**
  - fr: masculine, except "une skill", "une regex", "une sandbox", "la CLI".
  - es: masculine ("el commit", "el tag", "el diff", "el hash", "el prompt",
    "el token", "el shell", "el log", "el cron", "el stage", "el push"), except
    "la skill", "la regex", "la CLI", "la API".
  - de: "der Commit, Branch, Tag, Diff, Hash, Prompt, Cache, Proxy, Stream, Host,
    Port, Tab, Skill, Worktree", "die Shell, CLI", "das Snippet, Token".
  - pt-BR: masculine ("o commit", "o branch", "o diff", "o stash", "o token",
    "o log"), except "a tag", "a skill", "a CLI", "a API".
  - ko: no grammatical gender.
- **Verbs from kept nouns:**
  - fr: prefer a French verb plus the noun: "créer un commit", "faire un push".
    Avoid "commiter", "pusher", "stasher".
  - es and pt-BR: "hacer" or "fazer" plus the noun: "hacer commit", "fazer push".
    Avoid "commitar", "pushar", "stagear".
  - de: the verbs listed in the notes (committen, stagen, auschecken, pushen).
  - ko: noun plus a light verb or a noun phrase (커밋 생성, 푸시 실행). No invented verbs.
- **Imperative labels** use the infinitive in fr, es, de and pt-BR. ko uses the noun or the verb stem (저장, 취소, 세션 열기).
- **Stay consistent in a pair:** when a row says to translate, never write the
  English word in prose (es "rama", never "branch"). When a row says to keep,
  never translate it in some places.

### Git

| English | Meaning in TwiCC | fr | es | de | pt-BR | ko | Avoid / notes |
| --- | --- | --- | --- | --- | --- | --- | --- |
| committer | The person who applied a commit | committer (kept) | committer (kept) | Committer (kept) | committer (kept) | 커미터 | No standard translation exists. |
| author | The person who wrote a commit | auteur | autor | Autor | autor | 작성자 | - |
| branch tip | The newest commit of a branch | pointe de la branche | punta de la rama | Branch-Spitze | ponta do branch | 브랜치 끝 | - |
| tag (Git) | A Git tag | tag (kept) | tag (kept) | Tag (kept) | tag (kept) | 태그 | Avoid "étiquette", "etiqueta", "Etikett" and pt-BR "marca": they clash with the generic label. pt-BR gender: "a tag". |
| stage (verb) | Add changes to the Git staging area | indexer | hacer stage | stagen | adicionar ao stage | 스테이징 | fr: "indexer" is the official Git fr and VS Code fr word; "stage" means internship in French, so it is not kept. Labels: "Tout indexer", "Hacer stage de todo", "Alle stagen", "Adicionar tudo ao stage". Avoid es and pt-BR "preparar" and de "bereitstellen". |
| unstage (verb) | Remove changes from the staging area | désindexer | sacar del stage | unstagen | remover do stage | 스테이징 해제 | Labels: "Désindexer", "Sacar todo del stage", "Alle unstagen", "Remover tudo do stage". |
| staged / unstaged | The state badge of a file | indexé / non indexé | en stage / sin stage | Staged / Unstaged | no stage / fora do stage | 스테이지됨 / 스테이지 안 됨 | de: capitalized only on a badge; in prose "gestagte Datei", "ungestagt". Backend messages use the same words: "fichier indexé", "gestagte Datei", "no stage". |
| staged (pending apply) | Not Git: a setting that waits to be applied | programmée | pendiente | vorgemerkt | pendente | 대기 중 | Never reuse the Git stage word for this meaning. |
| untracked | A file that Git does not track | non suivi | sin seguimiento | nicht verfolgt | não rastreado | 추적되지 않음 | - |
| ignored (by Git) | A file that Git ignores | ignoré par Git | ignorado por Git | von Git ignoriert | ignorado pelo Git | Git 무시 | - |
| conflict | A merge conflict | conflit | conflicto | Konflikt | conflito | 충돌 | - |
| merge | Combine two branches; unmerged state | fusionner / non fusionné | fusionar / sin fusionar | zusammenführen / nicht zusammengeführt | merge (kept): fazer merge / sem merge | 병합 | Intentional difference: official Git and GitHub in fr, es and de translate; Git pt-BR keeps "merge" and Brazilian developers say it. Avoid pt-BR "mesclar", "mesclagem". |
| revert | Drop the unsaved edits of an open file and reload the saved version (also the Git revert of a commit) | rétablir | revertir | revertieren | reverter | 되돌리기 | fr has no cognate verb: "rétablir" is the VS Code fr word for "Revert File"; avoid "restaurer" (it names restore) and "annuler" (undo). de: avoid "Zurücksetzen" (reset) and "Rückgängig machen" (undo). |
| checkout | Switch the working copy to a branch or a commit; the working copy itself | checkout (kept) | checkout (kept) | Checkout (kept) | checkout (kept) | 체크아웃 | Verb: fr "faire un checkout", es "hacer checkout", de "auschecken" ("ausgecheckt"), pt-BR "fazer checkout". State "checked out": fr "en checkout", es "en checkout", de "ausgecheckt", pt-BR "em checkout". Source checkout: fr "checkout des sources", es "checkout del código fuente", de "Quell-Checkout", pt-BR "checkout do código-fonte". Avoid fr "extraire". |
| git log | The Git command, quoted in a backend error | `git log` (kept) | `git log` (kept) | `git log` (kept) | `git log` (kept) | `git log` (kept) | Always a code span. A UI label that means the commit history uses the history word: "historique Git", "historial de Git", "Git-Verlauf", "histórico do Git". |
| commit graph | The drawn graph of commits | graphe | gráfico | Graph (kept) | grafo | (unused) | ko: not in the catalog yet. Decide at first use. |
| Git root | The root directory of a repository | racine Git | raíz de Git | Git-Stammverzeichnis | raiz do Git | Git 루트 | - |
| clone | Copy a repository | cloner | clonar | klonen | clonar | (unused) | ko: not in the catalog yet. Decide at first use; default is the Hangul loanword or the kept English word, like the other developer terms. |
| upstream | The remote branch that a branch follows | upstream (kept) | upstream (kept) | Upstream (kept) | upstream (kept) | (unused) | ko: not in the catalog yet. Decide at first use; default is the Hangul loanword or the kept English word, like the other developer terms. |
| pull / push / fetch (Git) | Git network operations | pull / push / fetch (kept) | pull / push / fetch (kept) | Pull / Push / Fetch (kept) | pull / push / fetch (kept) | 풀 / 푸시 / 가져오기 | ko: "푸시" is for the Git operation and for device push notifications. Not for share updates (see push (share update)). |
| rebase | Replay commits on another base | rebase (kept) | rebase (kept) | Rebase (kept) | rebase (kept) | (unused) | ko: not in the catalog yet. Decide at first use; default is the Hangul loanword or the kept English word, like the other developer terms. Verb: fr "faire un rebase", es "hacer rebase", de "rebasen", pt-BR "fazer rebase". |
| stash | Save changes aside | stash (kept) | stash (kept) | Stash (kept) | stash (kept) | (unused) | ko: not in the catalog yet. Decide at first use; default is the Hangul loanword or the kept English word, like the other developer terms. Verb: es "hacer stash", de "stashen", pt-BR "fazer stash". Avoid fr "remisage". |
| cherry-pick | Apply one commit to another branch | cherry-pick (kept) | cherry-pick (kept) | Cherry-Pick (kept) | cherry-pick (kept) | (unused) | ko: not in the catalog yet. Decide at first use; default is the Hangul loanword or the kept English word, like the other developer terms. Keep the hyphen. de verb: "cherry-picken". |
| blame | Per-line authorship view | blame (kept) | blame (kept) | Blame (kept) | blame (kept) | (unused) | ko: not in the catalog yet. Decide at first use; default is the Hangul loanword or the kept English word, like the other developer terms. |
| hunk | One block of changes in a diff | hunk (kept) | hunk (kept) | Hunk (kept) | hunk (kept) | (unused) | ko: not in the catalog yet. Decide at first use; default is the Hangul loanword or the kept English word, like the other developer terms. Avoid es "fragmento", pt-BR "trecho" and "pedaço". |
| hash | A commit hash | hash (kept) | hash (kept) | Hash (kept) | hash (kept) | 해시 | es plural "hashes", de plural "Hashes". ko: "해시". |
| HEAD | The Git reference to the current commit | HEAD (kept) | HEAD (kept) | HEAD (kept) | HEAD (kept) | HEAD (kept) | Never translate. fr: masculine, "le HEAD actuel". |
| parent / child (commit) | Commits linked by ancestry | parents / enfants | padres / hijos | Eltern-Commit / Kind-Commit | commits pais / filhos | 부모 / 자식 커밋 | ko: not in the catalog yet. Use the Git word "부모" for commits. |
| push (share update) | Not Git: send an update to a share link | publier | enviar actualización | senden | enviar atualização | 업데이트 보내기 | Never use the Git word "push" for this meaning. ko: "업데이트 보내기"; never "푸시". |
| push (notification) | A push notification to a device | notification push | notificación push | Push-Benachrichtigung | notificação push | 푸시 알림 | Keep "push" in every language. |

### Development and operations

| English | Meaning in TwiCC | fr | es | de | pt-BR | ko | Avoid / notes |
| --- | --- | --- | --- | --- | --- | --- | --- |
| shell | A command shell | shell (kept) | shell (kept) | Shell (kept) | shell (kept) | 셸 | See also background shell. ko: "셸". |
| CLI | The command-line interface | CLI (kept) | CLI (kept) | CLI (kept) | CLI (kept) | CLI (kept) | Feminine everywhere: fr "la CLI", es "la CLI", de "die CLI", pt-BR "a CLI". Avoid fr "le CLI" and es "el CLI". |
| permission prompt | The dialog that asks to approve a tool call | demande d'autorisation | solicitud de permiso | Berechtigungsabfrage | solicitação de permissão | 권한 확인 | The word "prompt" alone means the user text (see prompt). |
| system prompt | The system instructions of a session | prompt système | prompt de sistema | System-Prompt | prompt de sistema | 시스템 프롬프트 | - |
| token (LLM) | A unit of model text | token (kept) | token (kept) | Token (kept) | token (kept) | 토큰 | Same word as token (auth). de plural: "Tokens"; neuter "das Token". |
| API key | A secret key for an API | clé d'API | clave de API | API-Schlüssel | chave de API | API 키 | - |
| API, SDK, OAuth, MCP, URL, UUID, HTTP, HTTPS, WebSocket, localhost | Acronyms and protocol names | API, SDK, OAuth, MCP, URL, UUID, HTTP, HTTPS, WebSocket, localhost (kept) | same (kept) | same (kept) | same (kept) | same (kept) | Verbatim. Gender: fr "l'API", es "la API", pt-BR "a API". |
| MCP client | A client of the TwiCC MCP server | client MCP | cliente MCP | MCP-Client | cliente MCP | MCP 클라이언트 | - |
| endpoint | A URL that serves an API | endpoint (kept) | endpoint (kept) | Endpoint (kept) | endpoint (kept) | 엔드포인트 | Avoid fr "point de terminaison", es "punto de conexión", de "Endpunkt". |
| tunnel | A network tunnel to reach TwiCC | tunnel | túnel | Tunnel | túnel | 터널 | Same word as English in fr and de. |
| remote access | Reach TwiCC from another machine | accès à distance | acceso remoto | Fernzugriff | acesso remoto | 원격 접근 | ko: "원격 접근". Avoid "액세스". |
| proxy | A proxy server | proxy (kept) | proxy (kept) | Proxy (kept) | proxy (kept) | 프록시 | de plural: "Proxys". |
| cache | A cache | cache (kept) | caché | Cache (kept) | cache (kept) | 캐시 | es: "caché" is the standard Spanish spelling of the same word. |
| daemon | A background service process | daemon (kept) | daemon (kept) | Daemon (kept) | daemon (kept) | (unused) | ko: not in the catalog yet. Decide at first use; default is the Hangul loanword or the kept English word, like the other developer terms. |
| PID | The operating-system process number | PID (kept) | PID (kept) | PID (kept) | PID (kept) | PID (kept) | Avoid fr "ID du processus", de "Prozess-ID" and pt-BR "ID do processo" when the label means the PID. |
| ID | An identifier | ID | ID | ID | ID | ID | One word everywhere, also in backend errors. Avoid fr "identifiant". es: "el ID". |
| LAN / loopback | Network kinds of an address | réseau local / loopback (kept) | red local / loopback (kept) | lokales Netzwerk / Loopback (kept) | rede local / loopback (kept) | LAN / loopback (kept) | - |
| socket | A network or tmux socket | socket (kept) | socket (kept) | Socket (kept) | socket (kept) | 소켓 | fr: "le socket". |
| example path | A placeholder path in an input hint | `/path/to/...` (kept) | `/path/to/...` (kept) | `/path/to/...` (kept) | `/path/to/...` (kept) | `/path/to/...` (kept) | Do not translate the segments (fr "/chemin/vers/", es "/ruta/a/"). |
| payload | The data of a request or a message | payload (kept) | payload (kept) | Payload (kept) | payload (kept) | payload (kept) | Use the plain word "données" / "datos" / "Daten" / "dados" in prose where no technical term is needed. Do not mix renderings for the same label. ko: Do not mix with "페이로드". |
| stream / streaming | Live output of a response; the streaming feature | stream / streaming (kept) | stream / streaming (kept) | Stream / Streaming (kept) | stream / streaming (kept) | 스트림 / 스트리밍 | Avoid fr "flux", es "flujo", pt-BR "fluxo" (es "flujo" clashes with "flujo de trabajo"). de verb: "streamen". |
| log (noun) | A log of events or output | log (kept) | log (kept) | Log (kept) | log (kept) | 로그 | Plural "logs" / "Logs". Avoid fr "journal", es "registro", de "Protokoll". pt-BR: "histórico" is only for history. |
| debug | Debug mode or view | débogage | depuración | Debug (kept) | depuração | 디버그 | Intentional difference: "Debuggen" is the German IT standard; fr, es and pt-BR use the official IDE word. |
| dump | A raw dump of data to a file | dump (kept) | dump (kept) | Dump (kept) | dump (kept) | dump (kept) | Verb: fr "écrire un dump", es "generar un dump", de "Dump erstellen", pt-BR "gerar um dump". Avoid "export" (a different feature), es "volcado", pt-BR "gravação". |
| lint | Static code check | lint (kept) | lint (kept) | Lint (kept) | lint (kept) | (unused) | ko: not in the catalog yet. Decide at first use; default is the Hangul loanword or the kept English word, like the other developer terms. de verb: "linten". |
| plugin | A TwiCC or provider plugin | plugin (kept) | plugin (kept) | Plugin (kept) | plugin (kept) | 플러그인 | ko: "플러그인". `{plugin}` is a placeholder. |
| skill | An agent skill | skill (kept) | skill (kept) | Skill (kept) | skill (kept) | 스킬 | Feminine in fr, es, pt-BR ("une skill", "la skill", "uma skill"); de "der Skill". Avoid "compétence", "habilidad", "Fähigkeit", "habilidade". |
| sandbox | The Codex execution sandbox | sandbox (kept) | sandbox (kept) | Sandbox (kept) | sandbox (kept) | (unused) | ko: not in the catalog yet. Decide at first use; default is the Hangul loanword or the kept English word, like the other developer terms. fr: "une sandbox". Avoid "bac à sable", "caja de arena", "caixa de areia". |
| regex | A regular expression | regex (kept) | regex (kept) | Regex (kept) | regex (kept) | (unused) | ko: not in the catalog yet. Decide at first use; default is the Hangul loanword or the kept English word, like the other developer terms. fr: "une regex". es plural "regexes", de plural "Regexes". Avoid fr "regexp", pt-BR "expressão regular". |
| glob | A file pattern with wildcards | glob (kept) | glob (kept) | Glob (kept) | glob (kept) | Glob (kept) | ko: Only in the tool name "Glob 도구". |
| wildcard | The `*` character of a pattern | caractère générique | comodín | Platzhalter | curinga | 와일드카드 | - |
| changelog | The list of release changes | changelog (kept) | changelog (kept) | Changelog (kept) | changelog (kept) | 변경 기록 | Avoid fr "journal des modifications", es "registro de cambios", de "Änderungsprotokoll". |
| fallback | A model that is used when the first one fails | de secours | alternativo | Ersatz- | alternativo | 대체 | Translate in sentences: fr "modèle de secours", es "modelo alternativo", de "Ersatzmodell", pt-BR "modelo alternativo". Avoid de "Fallback". |
| spawn | An agent starts another session | lancer ("lancée par") | generar ("generada por") | starten ("gestartet von") | criar ("criada por") | 생성 | Do not use "spawn" or "spawnen" in prose. ko: "에이전트 생성". |
| frame / iframe | An embedded page frame | frame / iframe (kept) | frame / iframe (kept) | Frame / iframe (kept) | frame / iframe (kept) | (unused) | ko: not in the catalog yet. Decide at first use; default is the Hangul loanword or the kept English word, like the other developer terms. Avoid es "marco". |
| header (HTTP) | An HTTP header | en-tête | encabezado | Header (kept) | cabeçalho | 헤더 | de: avoid "Kopfzeile". |
| screenshot | An image of the screen | capture d'écran | captura de pantalla | Screenshot (kept) | captura de tela | 스크린샷 | Intentional difference: fr, es and pt-BR use the term of their operating systems; de uses the German IT standard. |
| app | The Android application | application | aplicación | App (kept) | aplicativo | 앱 | One word per language. Avoid es "app" and pt-BR "app". |
| Chrome MCP | The Chrome MCP server | Chrome MCP | Chrome MCP | Chrome-MCP | Chrome MCP | Chrome MCP | Product name: fr and es keep the English order. Avoid fr "MCP Chrome" and es "MCP de Chrome". |
| Markdown, JSON, HTML, SVG, PDF, Mermaid, Android, Chrome | Format and product names | verbatim | verbatim | verbatim | verbatim | verbatim | Capitalize "Markdown". |

### Interface words

| English | Meaning in TwiCC | fr | es | de | pt-BR | ko | Avoid / notes |
| --- | --- | --- | --- | --- | --- | --- | --- |
| popover | A small floating panel | popover (kept) | popover (kept) | Popover (kept) | popover (kept) | popover (kept) | Avoid fr "fenêtre" and es "menú" for a popover. ko: Interface term kept in lowercase, as in "popover 열기". |
| overlay | A layer that covers part of the screen | superposition | superposición | Overlay (kept) | sobreposição | 오버레이 | Intentional difference: "Overlay" is the German UI standard. |
| inline | Shown inside the chat, not in a separate view | inline (kept) | inline (kept) | Inline (kept) | inline (kept) | 인라인 | Avoid fr "en ligne" and es "en línea": they read as "online". Avoid fr "incorporé". |
| template | A text pattern with variables (worktree directory template) | template (kept) | plantilla | Vorlage | template (kept) | 템플릿 | fr and pt-BR keep the English word because "modèle" and "modelo" name the AI model. |
| slash command | A `/command` typed in the composer | commande slash | comando slash | Slash-Befehl | comando slash | 슬래시 명령 | The `/word` stays verbatim. |
| viewport | The visible area of a page | viewport (kept) | viewport (kept) | Viewport (kept) | viewport (kept) | 뷰포트 | Avoid fr "fenêtre d'affichage". |
| scroll | Move the visible part of a list | défiler | desplazar | scrollen (kept) | rolar | 스크롤 | Prefer a label such as "go to top" / "go to bottom". Intentional difference: no natural German verb exists. |
| hover | Pointer over an element | survol | al pasar el cursor | Hover (kept) in compounds; "darüberfahren" as verb | passar o mouse | 마우스 오버 / 마우스를 올리면 | Do not leave the English word in fr, es and pt-BR. |
| icon | A small picture that stands for an item | icône | icono | Icon | ícone | 아이콘 | de: "Icon", never "Symbol". |
| badge | A small status label | badge (kept) | badge (kept) | Badge (kept) | badge (kept) | 배지 | - |
| chip | A small pill-shaped control | chip (kept) | chip (kept) | Chip (kept) | chip (kept) | 칩 | - |
| tooltip | A small hint on hover | infobulle | información sobre herramientas | Tooltip (kept) | dica de ferramenta | 툴팁 | Intentional difference: "Tooltip" is the German UI standard. |
| key names | Names of keyboard keys | touche Meta | tecla Meta | Meta-Taste | tecla Meta | Meta 키 | Chords stay English: `Alt+Shift+B`, `Ctrl+K`. |
