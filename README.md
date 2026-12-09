<div align="center">

<img src="assets/icon.png" width="96" alt="Scanner OCR Logo" />

# 🖨️ Scanner — Robô OCR de Classificação & Organização de Termos de TI

**Serviço autônomo em Python criado para facilitar muito o dia a dia dos colaboradores de TI e Administrativo**, transformando digitalizações brutas de scanner em **PDFs pesquisáveis (Ctrl+F)**, auto-rotacionados, classificados, renomeados e arquivados automaticamente em segundos.

![Python](https://img.shields.io/badge/Python_3.11+-3776AB?style=flat-square&logo=python&logoColor=white)
![Tesseract OCR](https://img.shields.io/badge/Tesseract_OCR_v5-0EA5E9?style=flat-square)
![Watchdog](https://img.shields.io/badge/Watchdog-Real--Time_Queue-10B981?style=flat-square)
![PDF Pesquisável](https://img.shields.io/badge/PDF_Pesquisável-Ctrl%2BF-6366F1?style=flat-square)
![Unittest](https://img.shields.io/badge/Testes_Unitários-unittest-22C55E?style=flat-square)

</div>

---

## 💡 Por que esta ferramenta facilita tanto o dia a dia?

No controle de ativos de TI (entregas e devoluções de notebooks, celulares, coletores, tablets e monitores), abrir cada arquivo saído do scanner, girar páginas de cabeça para baixo, ler o nome do colaborador, digitar o nome do arquivo no padrão correto e mover para a pasta definitiva consome horas toda semana — e facilmente gera arquivos fora de padrão.

Com o **Scanner**, o colaborador apenas **coloca as folhas no scanner e aperta digitalizar**. Em segundo plano e sem nenhuma janela atrapalhando o trabalho, o robô faz todo o processo sozinho, mantendo o acervo 100% padronizado e pesquisável por texto (`Ctrl+F`).

---

## ✨ Principais Funcionalidades

- **Monitoramento em Tempo Real & Resiliência (`Watchdog` + `queue.Queue`):** observa a pasta de entrada do scanner com debounce configurável, aguarda a liberação completa do arquivo pelo SO, processa em thread worker dedicada e mantém varredura periódica de contingência (a cada 5 minutos).
- **Instância Única Nativa (Windows Named Mutex):** impede execuções duplicadas mesmo com múltiplos atalhos ou reinicializações do Windows (`Iniciar_Scanner_Title.vbs` com `pythonw.exe` invisível).
- **Leitura Híbrida + Auto-Rotação (`90° / 180° / 270°`):** extrai texto digital nativo (`pypdf`) quando disponível ou executa OCR com **Tesseract v5 (`por` + `osd`) + Poppler**, corrigindo automaticamente páginas viradas e gerando **PDF pesquisável** com camada de texto embutida.
- **Classificação Rigorosa de Documentos:** aceita exclusivamente **Termos de Entrega/Responsabilidade** e **Termos de Devolução**. Documentos fora do escopo (ex.: Termos de Boas-Vindas, Evidências de Dano, Ordens de Serviço) são bloqueados e isolados na pasta de quarentena (`NAO_TERMO_`).
- **Detecção Inteligente de Equipamento e Colaborador:**
  - Reconhece **Notebook**, **Celular**, **Coletor** (ex.: Honeywell/Zebra mesmo com ruído de OCR), **Tablet**, **Desktop** e **Monitor**.
  - Higieniza ruídos de OCR (`CPF`, `CRF`, `CPE`, símbolos), aplica capitalização em português com preposições em minúsculo e bloqueia nomes da própria empresa (configuráveis em `config.json`).
- **Nomenclatura Padronizada & Proteção Anti-Colisão:** gera nomes limpos no padrão `{Tipo} {Equipamento} {Nome do Colaborador}.pdf` (ex.: `Entrega Notebook Lucas de Souza Oliveira.pdf`), anexando automaticamente a data extraída do documento (`_YYYY-MM-DD`) e horário em caso de múltiplos termos do mesmo colaborador — **nunca sobrescrevendo arquivos existentes**.
- **Quarentena Segura (`Termos_Revisao_Manual`) & Reprocessamento:** separa arquivos com prefixos claros (`ILEGIVEL_`, `NAO_TERMO_`, `REVISAR_`) e oferece CLI `--reprocessar-revisao`.
- **Logs Rotativos (`RotatingFileHandler`) & Suíte de Testes (`unittest`):** auditoria limpa em UTF-8 e testes unitários cobrindo classificação, equipamentos, OCR ruidoso, colisões e Mutex.

---

## 🗂️ Estrutura do Projeto

```text
Scanner/
├── organizador.py                  # Motor principal (Watchdog, Queue, Mutex, OCR, Auto-Rotação, PDF Pesquisável)
├── test_organizador.py             # Suíte de testes unitários (unittest)
├── config.example.json             # Modelo de configuração externa (copiar para config.json)
├── Iniciar_Scanner_Title.vbs       # Inicialização silenciosa em segundo plano no Windows (pythonw.exe)
├── requirements.txt                # Dependências Python
├── assets/
│   └── icon.png                    # Ícone do projeto
└── REGRAS_NEGOCIO_ARQUITETURA.txt  # Documentação completa de regras de negócio, fluxo e modelo de dados
```

---

## 🚀 Como Configurar e Executar

1. Instale **Python 3.11+**, **Tesseract-OCR** (com pacote de idiomas `por` e `osd`) e **Poppler** (para conversão de PDF).
2. Instale as dependências Python:
   ```bash
   pip install -r requirements.txt
   ```
3. Copie `config.example.json` para `config.json` e ajuste os caminhos (`pasta_base`, `caminho_tesseract`, `caminho_poppler` e `nomes_empresa_bloqueados`).
4. Execute em modo interativo ou em segundo plano:
   ```bash
   # Modo terminal (logs ao vivo)
   python organizador.py

   # Reprocessar arquivos da pasta de revisão manual
   python organizador.py --reprocessar-revisao

   # Executar testes unitários
   python -m unittest test_organizador.py -v
   ```

---

## 📄 Documentação Completa

Consulte [`REGRAS_NEGOCIO_ARQUITETURA.txt`](REGRAS_NEGOCIO_ARQUITETURA.txt) para todas as regras de classificação, fluxo de diretórios e modelagem de referência para banco relacional.
