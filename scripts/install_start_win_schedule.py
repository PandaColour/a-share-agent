"""Install the local macOS 05:00 desktop launcher; no market analysis is run here."""
import argparse
import os
from pathlib import Path
import plistlib
import subprocess


LABEL = 'com.panda.a-share-agent.start'


def launch_agent(root, home):
    paths = [root/'.venv/bin', home/'.local/bin', home/'.npm-global/bin',
             Path('/opt/homebrew/bin'), Path('/usr/local/bin'),
             Path('/usr/bin'), Path('/bin'), Path('/usr/sbin'), Path('/sbin')]
    return dict(Label=LABEL, ProgramArguments=['/bin/sh', str(root/'start_win.sh')],
                WorkingDirectory=str(root), LimitLoadToSessionType='Aqua',
                # start_win.sh returns after nohup; keep its application alive.
                AbandonProcessGroup=True,
                StartCalendarInterval=dict(Hour=5, Minute=0),
                EnvironmentVariables=dict(PATH=os.pathsep.join(map(str, paths))),
                StandardOutPath=str(root/'logs/start_win_schedule.log'),
                StandardErrorPath=str(root/'logs/start_win_schedule.error.log'))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--prepare-only', action='store_true', help='只生成配置，不安装定时任务')
    parser.add_argument('--plist', type=Path)
    args = parser.parse_args()
    root = Path(__file__).resolve().parents[1]
    target = args.plist or Path.home()/'Library/LaunchAgents'/f'{LABEL}.plist'
    target.parent.mkdir(parents=True, exist_ok=True)
    (root/'logs').mkdir(exist_ok=True)
    target.write_bytes(plistlib.dumps(launch_agent(root, Path.home())))
    target.chmod(0o644)
    if not args.prepare_only:
        domain = f'gui/{os.getuid()}'
        service = f'{domain}/{LABEL}'
        exists = subprocess.run(['launchctl','print',service], capture_output=True).returncode == 0
        if exists:
            subprocess.run(['launchctl','bootout',service], check=True)
        subprocess.run(['launchctl','enable',service], check=True)
        subprocess.run(['launchctl','bootstrap',domain,str(target)], check=True)
    print(f'{target}\n每天本机时间 05:00 调用 start_win.sh；应用已运行时跳过。')


if __name__ == '__main__':
    main()
