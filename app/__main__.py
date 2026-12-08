import argparse
import json
from contextlib import contextmanager
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Thread

from app.core import Fault, dump, origin, post
from app.intake.service import serve_hotline
from app.switch.service import serve_switch


@contextmanager
def running(server):
    with server:
        thread = Thread(target=server.serve_forever, kwargs={'poll_interval': 0.02}, daemon=True)
        thread.start()
        try:
            yield origin(server)
        finally:
            server.shutdown()
            thread.join()


def read_sample(path):
    with Path(path).open(encoding='utf-8') as source:
        return json.load(source)


def run_sample(url, sample):
    shift = sample['shift']
    try:
        report = post(url, 'report', report=f'report:{shift}')
    except Fault as error:
        if error.code != 'unknown_report':
            raise
        report = None
    if report is None:
        refs = {}
        for step in sample['steps']:
            payload = {key: refs[value[1:]] if isinstance(value, str) and value.startswith('@') else value
                       for key, value in step['body'].items()}
            try:
                result = post(url, step['op'], **payload)
            except Fault as error:
                if error.code != step.get('error'):
                    raise
                continue
            if 'error' in step:
                raise RuntimeError(f"expected refusal for {step['op']}")
            if 'save_tenure' in step:
                refs[step['save_tenure']] = result['tenure']
        report = post(url, 'report', report=f'report:{shift}')
    actual = {'totals': report['totals'],
              'segments': [[item['call'], item['start_at'], item['end_at'], item['seconds']]
                           for item in report['intervals']]}
    if actual != sample['expected']:
        raise RuntimeError(f"unexpected report for {shift}: {actual!r}")
    return report


def run_demo(directory, sample_path):
    directory.mkdir(parents=True, exist_ok=True)
    sample = read_sample(sample_path)
    with running(serve_switch(directory / 'switch.sqlite3')) as switch:
        with running(serve_hotline(directory / 'hotline.sqlite3', switch)) as hotline:
            report = run_sample(hotline, sample)
    print(dump(report))


def main():
    parser = argparse.ArgumentParser(description='柳桥社区电台热线')
    commands = parser.add_subparsers(dest='command', required=True)
    demo = commands.add_parser('demo')
    demo.add_argument('sample', type=Path)
    demo.add_argument('--directory', type=Path)
    serve = commands.add_parser('serve')
    serve.add_argument('--directory', type=Path, required=True)
    serve.add_argument('--hotline-port', type=int, default=8080)
    serve.add_argument('--switch-port', type=int, default=8081)
    serve.add_argument('--interrupt-policy', choices=('offer', 'connect'), default='offer')
    args = parser.parse_args()
    if args.command == 'demo':
        if args.directory is None:
            with TemporaryDirectory(prefix='hotline-demo-') as directory:
                run_demo(Path(directory), args.sample)
        else:
            run_demo(args.directory, args.sample)
        return
    args.directory.mkdir(parents=True, exist_ok=True)
    with running(serve_switch(args.directory / 'switch.sqlite3', args.switch_port)) as switch:
        with serve_hotline(args.directory / 'hotline.sqlite3', switch, args.hotline_port,
                           args.interrupt_policy) as hotline:
            print(origin(hotline), flush=True)
            try:
                hotline.serve_forever()
            except KeyboardInterrupt:
                return


if __name__ == '__main__':
    main()
