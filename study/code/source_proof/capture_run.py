"""Install read-and-copy trace hooks only in a selected fresh replay process."""
import runpy
import importlib
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

if __name__ == '__main__':
    system = sys.argv[1]
    if sys.argv[2:3] == ['--frozen-module']:
        # The original launcher starts another process in its frozen checkout.
        # Install the hooks THERE, not in the parent that merely creates it.
        # Giving cwd priority also avoids importing the mutable /app tree.
        sys.path.insert(0, str(Path.cwd()))
        if not any(option in sys.argv[3:] for option in ('--help', '-h')):
            from source_audit.capture import install
            install(system, Path('/traces') / system)
        sys.argv = [system, *sys.argv[3:]]
        runpy.run_module(system, run_name='__main__')
    else:
        sys.path.insert(0, '/app')
        launcher = importlib.import_module('scripts.run_' + system + '_study')
        original_execute = launcher.execute

        def frozen_child(command, directory):
            if command[:4] != [sys.executable, '-B', '-m', system]:
                raise ValueError('Unexpected frozen child command')
            return original_execute([sys.executable, '-B', '/audit/capture_run.py',
                                     system, '--frozen-module', *command[4:]], directory)

        launcher.execute = frozen_child
        raise SystemExit(launcher.main(sys.argv[2:]))
