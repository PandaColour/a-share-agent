import json
from unittest.mock import patch


def test_configured_output_root_used_by_desktop_cli_and_pool(tmp_path):
    from src.utils import app_config
    from src.qt.analysis_controller import AnalysisController
    from src.utils.hold_stock_io import ensure_hold_stock_file
    config = tmp_path/'config.json'
    config.write_text(json.dumps({'output_dir':'custom-output', 'agent_max_retries':2}))
    with patch.object(app_config, 'CONFIG_PATH', config):
        root = tmp_path/'custom-output'
        assert app_config.get_output_dir() == root
        assert AnalysisController().output_dir == root
        assert ensure_hold_stock_file().parent == root
        import main
        with patch('src.research.workflow.run_research_workflow', return_value={'ok':True, 'stocks':[]}) as execute:
            assert main.main(['--mode','select']) == 0
        assert execute.call_args.args[0].output_dir == str(root)
        assert app_config.get_output_dir(tmp_path/'override') == tmp_path/'override'
        config.write_text(json.dumps({'output_dir':'next-output'}))
        assert app_config.get_output_dir() == tmp_path/'next-output'
