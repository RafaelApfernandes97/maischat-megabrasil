# Integracao Quickin - Candidatos

Este projeto cadastra candidaturas automaticamente na primeira etapa da vaga usando os endpoints públicos da Quickin:

- `POST /public/{account_id}/media/multipart`
- `POST /public/{account_id}/apply`

Atualizações de candidatos que já possuem ID continuam usando:

- `PUT /accounts/{account_id}/candidates/{id}`

## Configuracao

Copie `.env.example` para `.env` e preencha:

```env
QUICKIN_ACCOUNT_ID=seu_account_id
QUICKIN_TOKEN=seu_token
```

## Arquivo de candidatos

Use `candidates.example.json` como modelo.

Quando um candidato tiver `quickin_id` ou `id`, a rotina faz `PUT`.
Quando nao tiver, faz `POST`.

Para cadastrar em uma vaga, voce pode informar:

- `job_id`, quando ja tiver o ID interno da Quickin.
- `job_code`, quando tiver apenas o codigo da vaga, por exemplo `#SOS1601`.

Como a API da Quickin documentada recebe `job_id`, o `job_code` precisa estar mapeado em um arquivo `job_codes.json`.

Modelo:

```json
{
  "#SOS1601": "1234567891224889"
}
```

## Executar

Validar sem enviar:

```powershell
python .\sync_candidates.py .\candidates.example.json --dry-run
```

Validar usando mapa de codigos de vagas:

```powershell
python .\sync_candidates.py .\candidates.json --job-map .\job_codes.json --dry-run
```

Enviar para a Quickin:

```powershell
python .\sync_candidates.py .\candidates.json --job-map .\job_codes.json
```

Consultar listas auxiliares da Quickin:

```powershell
python .\sync_candidates.py --resources
```

## Webhook de conversas

O webhook recebe o JSON de conversa em `POST /webhook/conversations`, extrai os dados do candidato e usa `entry.tags[].tag` como codigo da vaga. Somente o evento `closedProtocol` (encerramento do protocolo) cria uma candidatura; os demais eventos, como `queueProtocol` (entrada na fila), `edicao` e `revalidacao`, são respondidos com `status: ignored`.

Exemplo:

```json
{
  "event": "closedProtocol",
  "entry": {
    "protocol_number": "17805106290448629",
    "contact": {
      "name": "Rafael Fernandes",
      "whatsappId": "5511911761633"
    },
    "tags": [
      {
        "_id": "60be6b9ac670d80845ccdd13",
        "tag": "SOS1601"
      }
    ],
    "messages": [
      {
        "direction": "incoming",
        "message_type": "text",
        "message": "Email: rafael@example.com"
      }
    ]
  }
}
```

Rodar sem enviar para a Quickin:

```powershell
python .\webhook_server.py --host 127.0.0.1 --port 8090 --dry-run
```

Testar:

```powershell
Invoke-RestMethod -Method Post -Uri 'http://127.0.0.1:8090/webhook/conversations' -ContentType 'application/json' -InFile '.\conversation.sample.json'
```

Rodar criando candidatos:

```powershell
python .\webhook_server.py --host 0.0.0.0 --port 8090
```

O modo `--dry-run` e o modo real usam chaves de deduplicação separadas. Assim, um protocolo validado em teste ainda pode ser processado uma vez em produção.

A API pública da Quickin exige `email` e `gdpr_consent`. Quando a conversa não contém e-mail, a integração cria um identificador não roteável e estável no formato `whatsapp-<numero>@sem-email.invalid`; o telefone real continua sendo enviado normalmente.

Quando o protocolo contém uma mensagem recebida com `message_type: file` e um PDF em `fileData`, a integração baixa e envia esse currículo original. A URL deve usar HTTPS e, por padrão, o host `s3.mais.chat`; o tamanho máximo é 10 MB. Se o link estiver expirado ou o arquivo for inválido, a integração gera o currículo automático como fallback. Esses limites podem ser alterados com `RESUME_ALLOWED_HOSTS` e `RESUME_MAX_BYTES`.

Executar os testes automatizados:

```powershell
python -m unittest discover -s tests -v
```

Opcionalmente configure `WEBHOOK_SECRET` e envie o mesmo valor no header `X-Webhook-Secret`.

Logs de debug:

```env
LOG_LEVEL=DEBUG
WEBHOOK_LOG_FILE=logs/webhook.log
WEBHOOK_STORE_FILE=data/processed_webhooks.json
```

Para acompanhar os logs em tempo real:

```powershell
Get-Content .\logs\webhook.log -Wait
```

## Campos suportados

A rotina aceita os campos documentados pela Quickin, incluindo:

- `name`, `email`, `gender`, `birth_date`, `phones`
- `country`, `region`, `city`, `neighborhood`, `address`, `zipcode`
- `headline`, `summary`, `salary`, `position_category`, `experience_level`
- `disability`, `disability_comment`, `tags`, `pages`, `job_id`
- `custom_fields`, `experiences`, `educations`, `languages`
- `job_code` como atalho local para preencher `job_id`

No cadastro público, apenas os campos documentados pelo endpoint `/apply` são enviados. Campos locais como `custom_fields` continuam disponíveis para gerar o resumo e controlar o processamento, mas não são enviados como propriedades desconhecidas à API pública.

Validacoes basicas locais sao feitas antes do envio para evitar chamadas obviamente invalidas.
