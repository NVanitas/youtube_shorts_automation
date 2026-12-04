# Postar os Shorts no Facebook e no Instagram (Reels) automaticamente

Depois de configurado, **cada Short publicado no YouTube também vira Reel** na sua Página do Facebook
e no seu Instagram profissional, com a mesma legenda (título + "Follow for a new deep sea fact
every day!" + hashtags). É o mesmo vídeo, sem marca d'água, então nenhuma das plataformas o trata
como repost de outro app.

- Se os segredos não estiverem configurados, o pipeline só pula essa parte.
- Se o Facebook ou o Instagram der erro, o erro aparece no log e o YouTube segue normal. Nada trava.
- Leva uns 20–30 minutos, uma vez só.

---

## Passo 1 — Página do Facebook

1. Acesse <https://www.facebook.com/pages/create>.
2. Nome sugerido: **Nicosaurus**. Categoria: algo como *Criador de vídeo* ou *Educação*.
3. Use a mesma foto de perfil do canal.

Você precisa ser **administrador (acesso total)** da Página.

## Passo 2 — Instagram profissional, vinculado à Página

1. No app do Instagram: **Configurações → Tipo de conta e ferramentas → Mudar para conta profissional**.
   Escolha **Criador de conteúdo** ou **Empresa** (as duas funcionam).
2. Vincule à Página: no Instagram, **Editar perfil → Página → Conectar**, e escolha a Página do passo 1.
   (Ou no Facebook: **Meta Business Suite → Configurações → Contas → Instagram → Conectar**.)

Sem esse vínculo, só o Facebook recebe os Reels.

> Se a Meta pedir **Autorização de publicação na Página (PPA)**, conclua a verificação.
> Enquanto ela estiver pendente, a API não consegue publicar no Instagram.

## Passo 3 — Criar o app de desenvolvedor da Meta

1. Entre em <https://developers.facebook.com> com a sua conta do Facebook e clique em **Começar**.
   Pode pedir a verificação do telefone.
2. Clique em **Meus apps → Criar app**. Nome: `nicosaurus-crosspost`, por exemplo.
3. A Meta muda essa tela com frequência:
   - se ela pedir um **caso de uso**, marque os que falam de *gerenciar a Página* e de
     *publicar/gerenciar conteúdo no Instagram*;
   - se aparecer **Outro**, escolha *Outro → Empresa*;
   - se pedir um portfólio empresarial, pode pular ou usar o seu.
4. Dentro do app, se houver **Adicionar produto**, adicione **Instagram** e escolha a opção
   **"API com login do Facebook"** (*Instagram API with Facebook Login*).
5. Em **Configurações do app → Básico**, copie o **ID do app** e a **Chave secreta do app**.

O app pode ficar no **modo de desenvolvimento**, sem precisar de análise da Meta. Como ele só publica
na sua própria Página e no seu próprio Instagram, e você é administrador do app, as permissões
funcionam assim mesmo.

## Passo 4 — Gerar o token com as permissões

1. Abra o **Graph API Explorer**: <https://developers.facebook.com/tools/explorer>.
2. À direita, em **Meta App**, escolha o app do passo 3. Em **Usuário ou Página**, deixe *Token do usuário*.
3. Em **Permissões**, adicione estas cinco:
   - `pages_show_list`
   - `pages_read_engagement`
   - `pages_manage_posts`
   - `instagram_basic`
   - `instagram_content_publish`

   Se a sua Página está dentro de um portfólio empresarial (Business Manager), adicione também
   `business_management`. Se a Meta reclamar de permissão, adicione `ads_read` e `ads_management`:
   a documentação pede essas duas quando o acesso à Página vem do Business Manager.
4. Clique em **Generate Access Token**. Na janela que abrir, **marque a sua Página e a sua conta do
   Instagram** e confirme.
5. Copie o token. Ele expira em cerca de 1 hora, então já vá direto para o passo 5.

## Passo 5 — Transformar em token permanente (o script faz isso)

Na pasta do projeto, rode:

```powershell
.\.venv\Scripts\python.exe meta_token_helper.py
```

Cole o ID do app, a chave secreta e o token. Os dois últimos ficam ocultos enquanto você digita.
O script:

1. troca o token por um de longa duração;
2. confere se as 5 permissões foram concedidas;
3. mostra a sua Página e o Instagram vinculado;
4. confirma que o token da Página **nunca expira**;
5. pergunta se deve salvar os valores no `.env` (para rodar localmente) e se deve enviá-los aos
   **Secrets do GitHub** (isso usa o `gh`, que precisa estar logado).

Para testar sem publicar nada:

```powershell
.\.venv\Scripts\python.exe cross_poster.py --check
```

Deve aparecer `Facebook Page OK: ...` e `Instagram OK: @...`.

## Passo 6 — Secrets do GitHub (se não usou o `gh` no passo 5)

1. Abra <https://github.com/NVanitas/youtube_shorts_automation/settings/secrets/actions>.
2. Clique em **New repository secret** e crie os três segredos, com os valores que o script mostrou:

| Nome | Valor |
| --- | --- |
| `META_PAGE_ID` | ID da Página |
| `META_PAGE_TOKEN` | token da Página (o mais longo) |
| `IG_USER_ID` | ID do Instagram |

Pronto: a partir da próxima execução agendada, cada Short também sai no Facebook e no Instagram.

---

## Como saber se funcionou

- No GitHub, vá em **Actions → a execução → Run Pipeline**. O log deve mostrar
  `[CROSSPOST] facebook: published (id ...)` e `[CROSSPOST] instagram: published (id ...)`.
- Em `used_scripts_history.json`, cada item de `uploads` ganha um campo `crosspost` com os ids.
- Para testar com um vídeo específico **de verdade**, rode o comando abaixo. Ele publica de fato:

  ```powershell
  .\.venv\Scripts\python.exe cross_poster.py --post published\ARQUIVO.mp4 "legenda"
  ```

## Problemas comuns

| Mensagem no log | O que fazer |
| --- | --- |
| `code 190` / *redo step 5* | O token foi invalidado: senha trocada, app removido ou token que não era permanente. Refaça os passos 4 e 5. |
| `code 10` ou `code 200` / *missing permission* | Falta alguma permissão. Refaça o passo 4 marcando todas, depois o passo 5. |
| `Instagram: not linked` (no script) | Refaça o passo 2 e depois o passo 5. |
| `container ERROR` (Instagram) | O vídeo foi recusado no processamento. Veja a mensagem; os Shorts gerados já seguem o formato pedido (9:16, 1080×1920, menos de 90 s). |
| `Meta secrets not set` | Os segredos não chegaram ao Actions. Confira os nomes no passo 6. |

Limites da Meta: 30 Reels por dia no Facebook e 100 posts por dia no Instagram. O canal publica 2.

## Rótulo de IA

Os Reels vão com a divulgação de IA da Meta (`is_ai_generated=true`, que aparece como **"Info de IA"**).
A narração é voz sintética e o roteiro é gerado por IA, e a política da Meta pede que conteúdo com
áudio realista criado por IA seja identificado. Recomendo manter assim: conteúdo não rotulado que a
Meta detecta como IA pode ser rotulado do mesmo jeito e ainda contar contra a conta. Se mesmo assim
quiser desligar, crie a variável `META_AI_LABEL=0`.

## Segurança

O `META_PAGE_TOKEN` permite publicar na sua Página e no seu Instagram:

- não compartilhe esse valor e não o coloque em arquivos do repositório (o `.env` já está no `.gitignore`);
- se ele vazar, remova o app em **Facebook → Configurações → Integrações comerciais** e refaça os passos 4 e 5.

---

## Dá para ganhar dinheiro no Facebook/Instagram com isso?

Em resumo honesto: **pode ajudar, mas não conte com isso no começo.**

- **Facebook.** A Meta tem um programa de **monetização de conteúdo** que paga por desempenho de
  Reels e vídeos. Ele já mudou de nome e de regras várias vezes, e a disponibilidade depende do país.
  Muitas vezes o acesso é **por convite** e exige cumprir as *Políticas de Monetização de Parceiros e
  de Conteúdo*. Para ver se a sua Página está elegível, abra **Painel profissional → Monetização** ou
  **Meta Business Suite → Monetização**. Os valores por visualização costumam ser baixos e variam muito.
- **Instagram.** Na maioria dos países não há divisão de receita de anúncios em Reels; bônus pontuais
  vêm só por convite. O valor real está em **crescer a audiência**: mais pessoas conhecem o
  Nicosaurus, há mais chance de virarem inscritos no YouTube e de surgirem parcerias com marcas.
- **Originalidade.** A Meta reduz o alcance e corta a monetização de conteúdo **não original**, ou seja,
  repost de vídeos de outras pessoas. Os vídeos são seus, então tudo certo. Ainda assim, conteúdo
  "produzido em massa" e repetitivo pode ser visto como de baixo valor. Os agentes de qualidade do
  pipeline (revisão de roteiro, de ganchos e de vídeo) existem justamente para evitar isso.

O caminho principal de receita continua sendo o **YouTube (YPP)**. O Facebook e o Instagram aumentam
o alcance do mesmo trabalho sem custo extra.
