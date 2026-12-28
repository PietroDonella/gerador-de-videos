# Gerador de vídeos

Aplicativo local para criar vídeos verticais 9:16 a partir do áudio de um depoimento.

## Como abrir

Dê dois cliques em `Abrir Gerador.exe`.

Na primeira vez, o executável baixa e instala sozinho o que faltar: Python, se o computador ainda não tiver, as bibliotecas do aplicativo e o conversor de vídeo. Depois disso, o navegador abre direto. Não é preciso usar o Prompt de Comando.

Para encerrar, feche a janela pequena do Gerador de vídeos.

## Como usar

1. Envie o áudio do depoimento.
2. Se quiser, envie a foto da participante e uma ou mais fotos de fundo.
3. Monte o quadro arrastando os textos, a foto, a onda e a legenda.
4. Transcreva o áudio e revise o texto na tabela.
5. Gere o vídeo e baixe o arquivo.

Os ajustes de cor, velocidade da onda e tela final ficam em **Ajustes de cor, onda e tela final**.

## Pasta do projeto

| Arquivo | Função |
|---------|--------|
| `Abrir Gerador.exe` | Abre o aplicativo e instala as dependências |
| `AbrirGerador.cs` | Código do abridor do Windows |
| `app.py` | Tela do aplicativo |
| `launcher.py` | Preparação automática usada pelo executável |
| `renderer.py` | Montagem do vídeo |
| `transcriber.py` | Transcrição do áudio |
| `requirements.txt` | Lista das bibliotecas instaladas na primeira abertura |

Os vídeos gerados ficam em `output/audiograma.mp4`.
