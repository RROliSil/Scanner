import os
import tempfile
import unittest

import organizador as org


class TestClassificacaoTermo(unittest.TestCase):
    def test_entrega_com_clausula_de_devolucao_no_corpo(self):
        texto = """
        Empresa Exemplo
        TERMO DE RESPONSABILIDADE
        CONTROLE DE ATIVO DE TI
        Colaborador: Maria Silva de Araújo Lourenço CPF: 123.456.789-00
        1. DETALHES DO EQUIPAMENTO
        Celular Samsung Galaxy A03 Patrimônio / IMEI: 350000000000000
        2. Condições Gerais
        Devolução: O equipamento deverá ser devolvido imediatamente em caso de desligamento.
        """
        self.assertEqual(org.classificar_tipo_termo(texto), "Entrega")

    def test_devolucao_padrao(self):
        texto = """
        Empresa Exemplo
        TERMO DE DEVOLUÇÃO
        CONTROLE DE ATIVO DE TI
        PROTOCOLO: TI-2026-000699
        Colaborador: João Pedro Silva de Oliveira CPF: 123.456.789-00
        Declaro que devolvi à Empresa Exemplo os equipamentos descritos abaixo.
        """
        self.assertEqual(org.classificar_tipo_termo(texto), "Devolucao")

    def test_rejeita_boas_vindas(self):
        texto = """
        Empresa Exemplo Distribuição e Logística LTDA
        Termo de Boas-Vindas
        Prezado(a) usuário(a), você precisa ter acesso, como nome da conta e senha para acesso a rede interna.
        Politicas de uso da Internet.
        """
        self.assertIsNone(org.classificar_tipo_termo(texto))

    def test_rejeita_anexo_evidencia_de_dano(self):
        texto = """
        ANEXO: EVIDÊNCIA DE DANO / OCORRÊNCIA
        Colaborador: Ana Beatriz Lopes da Cruz | Ativo: Celular Samsung Galaxy A03
        """
        self.assertIsNone(org.classificar_tipo_termo(texto))

    def test_rejeita_ordem_de_servico(self):
        texto = """
        Dados do Cliente
        Nome: EMPRESA EXEMPLO
        CPF/CNPJ: 00.000.000/0001-00
        Relato do cliente: Tela quebrada. Previsão de entrega em 5 dias.
        """
        self.assertIsNone(org.classificar_tipo_termo(texto))


class TestIdentificacaoEquipamento(unittest.TestCase):
    def test_celular_explicito(self):
        texto = """
        1. DETALHES DO EQUIPAMENTO
        Descrição do Item Identificação
        Celular Samsung Galaxy M13 Patrimônio / IMEI: 351234567890123
        """
        self.assertEqual(org.identificar_tipo_equipamento(texto), "Celular")

    def test_celular_como_equipamento_galaxy_ou_e7_power(self):
        t1 = "1. DETALHES DO EQUIPAMENTO\nEquipamento Galaxy AO3 Patrimônio / IMEI: 3512345"
        t2 = "1. DETALHES DO EQUIPAMENTO\nEquipamento E7 Power Patrimônio / IMEI: 3512345"
        self.assertEqual(org.identificar_tipo_equipamento(t1), "Celular")
        self.assertEqual(org.identificar_tipo_equipamento(t2), "Celular")

    def test_notebook_explicito_e_por_modelo_dell(self):
        t1 = "1. DETALHES DO EQUIPAMENTO\nNotebook Dell Inspiron 15 3530 Patrimônio / IMEI: NOTEI2"
        t2 = "1. DETALHES DO EQUIPAMENTO\nEquipamento Dell Inspiron 15 3530 Patrimônio / IMEI: NOTEM"
        self.assertEqual(org.identificar_tipo_equipamento(t1), "Notebook")
        self.assertEqual(org.identificar_tipo_equipamento(t2), "Notebook")

    def test_coletor_honeywell_e_ocr_ruido(self):
        t1 = "1. DETALHES DO EQUIPAMENTO\nColetor Honeywell Coletor EDA61K Patrimônio: COLETORO9"
        t2 = "1. DETALHES DO EQUIPAMENTO\nEquipamento EDAG1K Patrimônio / IMEI: COLETOR13"
        self.assertEqual(org.identificar_tipo_equipamento(t1), "Coletor")
        self.assertEqual(org.identificar_tipo_equipamento(t2), "Coletor")

    def test_desktop_e_monitor_dell_nao_viram_notebook(self):
        t1 = "1. DETALHES DO EQUIPAMENTO\nDesktop Dell OptiPlex 7010"
        t2 = "1. DETALHES DO EQUIPAMENTO\nMonitor Dell 24 Polegadas"
        self.assertEqual(org.identificar_tipo_equipamento(t1), "Desktop")
        self.assertEqual(org.identificar_tipo_equipamento(t2), "Monitor")


class TestExtracaoNomeEData(unittest.TestCase):
    def test_nome_com_erro_ocr_crf_e_cpe(self):
        texto1 = "Colaborador: Carlos Eduardo Vieira da Silva CRF , 123456\nCargo: Promotor"
        texto2 = "Colaborador: Fernanda Ramos Costa CPE 123456\nSetor: 101"
        self.assertEqual(org.extrair_nome_colaborador(texto1), "Carlos Eduardo Vieira da Silva")
        self.assertEqual(org.extrair_nome_colaborador(texto2), "Fernanda Ramos Costa")

    def test_nome_nao_vaza_para_ativo_com_pipe(self):
        texto = "Colaborador: Ana Beatriz Lopes da Cruz | Ativo: Celular Samsung Galaxy A03"
        self.assertEqual(org.extrair_nome_colaborador(texto), "Ana Beatriz Lopes da Cruz")

    def test_nao_captura_nome_no_meio_de_paragrafo(self):
        texto = "Nele voce encontrara como nome da conta e senha para acesso a rede interna."
        self.assertEqual(org.extrair_nome_colaborador(texto), "")

    def test_rejeita_nome_da_propria_empresa(self):
        texto = "Nome: EMPRESA EXEMPLO"
        self.assertEqual(org.extrair_nome_colaborador(texto), "")

    def test_preposicoes_em_minusculo(self):
        self.assertEqual(
            org.limpar_nome("MARIA SILVA DE ARAÚJO DOS SANTOS"),
            "Maria Silva de Araújo dos Santos",
        )

    def test_extrair_data_termo(self):
        t1 = "São José dos Campos, terça-feira, 8 de dezembro de 2026"
        t2 = "23/10/2026, 07:41 Termo IT Asset 360"
        self.assertEqual(org.extrair_data_termo(t1), "2026-12-08")
        self.assertEqual(org.extrair_data_termo(t2), "2026-10-23")


class TestNomenclaturaEColisao(unittest.TestCase):
    def test_opcao_a_e_colisao_com_data(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            p1 = org.montar_caminho_destino_unico(
                tmpdir, "Entrega", "Notebook", "Lucas de Souza Oliveira", ".pdf", "2026-12-08"
            )
            self.assertEqual(os.path.basename(p1), "Entrega Notebook Lucas de Souza Oliveira.pdf")
            open(p1, "wb").close()

            p2 = org.montar_caminho_destino_unico(
                tmpdir, "Entrega", "Notebook", "Lucas de Souza Oliveira", ".pdf", "2026-12-08"
            )
            self.assertEqual(
                os.path.basename(p2), "Entrega Notebook Lucas de Souza Oliveira_2026-12-08.pdf"
            )
            open(p2, "wb").close()

            p3 = org.montar_caminho_destino_unico(
                tmpdir, "Entrega", "Notebook", "Lucas de Souza Oliveira", ".pdf", "2026-12-08"
            )
            self.assertTrue(
                os.path.basename(p3).startswith("Entrega Notebook Lucas de Souza Oliveira_2026-12-08_")
            )

    def test_revisao_nao_duplica_prefixo(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            p = org.montar_caminho_revisao_unico(tmpdir, "NAO_TERMO_", "REVISAR_scan01.pdf")
            self.assertEqual(os.path.basename(p), "NAO_TERMO_scan01.pdf")


class TestSingleInstanceLock(unittest.TestCase):
    def test_mutex_impede_segunda_instancia(self):
        nome_teste = f"Local\\TestOrganizadorMutex_{os.getpid()}"
        lock1 = org.SingleInstanceLock(nome=nome_teste)
        lock2 = org.SingleInstanceLock(nome=nome_teste)
        try:
            self.assertTrue(lock1.adquirir())
            self.assertFalse(lock2.adquirir())
        finally:
            lock2.liberar()
            lock1.liberar()

        # Após liberar, nova instância pode adquirir novamente
        lock3 = org.SingleInstanceLock(nome=nome_teste)
        try:
            self.assertTrue(lock3.adquirir())
        finally:
            lock3.liberar()


if __name__ == "__main__":
    unittest.main(verbosity=2)
