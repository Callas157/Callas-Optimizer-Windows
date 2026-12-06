# Instruções para agentes

Classifique o escopo antes de implementar. Ajustes restritos à interface, como layout, ícones, textos e indicadores informativos, seguem direto para implementação e publicação. Mudanças substanciais em funções, permissões, dados ou no atualizador exigem backup da versão estável atual no Google Drive. Inspecione a pasta da versão e reutilize a cópia verificada quando ela existir. Siga [BACKUP_NO_GOOGLE_DRIVE.md](BACKUP_NO_GOOGLE_DRIVE.md).

Quando o usuário pedir uma atualização do aplicativo, implemente e publique a versão estável no mesmo trabalho. A avaliação do usuário acontece depois da publicação. Prepare uma prévia separada apenas quando ele pedir. Siga [PUBLICAR_NO_GITHUB.md](PUBLICAR_NO_GITHUB.md).

- Acione o workflow oficial de publicação pela `main` ou pela tag da versão. As verificações automáticas do workflow fazem parte da publicação.
- Ao entregar uma atualização publicada, confirme que a API pública `/releases/latest` retorna a nova tag e o Setup com digest SHA-256. Rode a consulta com o atualizador da versão estável anterior e registre o retorno `AVAILABLE|vX.Y.Z`.
- Mantenha o link direto do instalador estável no topo do README, antes da imagem. Toda Release começa com o link do Setup da própria tag e inclui apenas as notas daquela versão. O histórico completo fica em `CHANGELOG.md`.
- Entregue a atualização pelo canal estável do aplicativo. Oriente quem já instalou o Callas a usar **Verificar atualização** e confirmar. O aplicativo baixa o instalador oficial.

## Economia de tokens

No início de cada conversa, antes de analisar a tarefa, carregue `$ultracave` e `$caveman-compress` quando disponíveis. Use `ultracave` para responder de forma concisa, preservando os detalhes técnicos. Use `caveman-compress` apenas quando o usuário pedir a compressão de um arquivo e indicar seu caminho.
