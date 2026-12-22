import os
import typing
import typer
import rich
import rich.table
import warnings

def print_json_data(data): rich.print_json(data=data)

app = typer.Typer()


@app.command()
def vpn():
    import mupif.monitor
    print_json_data(mupif.monitor.vpnInfo())


@app.command()
def version():
    import mupif.util
    print_json_data(mupif.util.getVersion()._asdict())


@app.command()
def servers():
    import mupif.monitor, mupif.pyroutil
    print_json_data([info.model_dump(mode='json') for info in mupif.monitor.jobmanInfo(ns=mupif.pyroutil.connectNameserver())])

@app.command()
def jobmans():
    warnings.warn('"jobmans" command is deprecated, use "servers" instead.',DeprecationWarning,stacklevel=2)
    return servers()


@app.command()
def schedulers():
    import mupif.monitor, mupif.pyroutil
    print_json_data([info.model_dump(mode='json') for info in mupif.monitor.schedulerInfo(ns=mupif.pyroutil.connectNameserver())])


@app.command()
def schedmon(timeout:float=1):
    import mupif as mp
    import mupif.pyroutil
    import mupif.monitor
    import time, datetime
    import rich.live, rich.console, rich.text, rich.tree

    def exeStatusStyle(stat):
        return {'processed': 'blue', 'scheduled': 'cyan', 'running': 'yellow', 'finished': 'green', 'failed': 'red'}[stat.lower()]

    ns = mp.pyroutil.connectNameserver()

    with rich.live.Live(console=rich.console.Console(markup=True), refresh_per_second=2) as live:
        while True:
            ssi = mp.monitor.schedulerInfo(ns,timeout=timeout)
            tree = rich.tree.Tree(f'Schedulers at {datetime.datetime.now().isoformat(timespec="seconds", sep=" ")} [cyan](timeout {timeout}s)[/cyan]')
            for si in ssi:
                if si is None or not si.available:
                    # registered in the nameserver, but did not answer
                    what = f'{si.ns.name} at {si.ns.uri}: {si.error}' if si is not None else f'timeout={timeout}'
                    tree.add(rich.text.Text(f'Unable to retrieve scheduler data ({what})', style='red'))
                    continue
                tree2 = tree.add(f'{si.ns.name} at {si.ns.uri}')
                nt = si.numTasks
                tree2.add(rich.text.Text.from_markup(', '.join([f'{st}: [{exeStatusStyle(st)}]{getattr(nt,st)}[/]' for st in ('processed', 'scheduled', 'running', 'finished', 'failed')])))
                tab = rich.table.Table('WEid', 'Wid', 'status', 'start/finish')
                for lex in si.lastExecutions:
                    tab.add_row(lex.weid, lex.wid, rich.text.Text(lex.status, style=exeStatusStyle(lex.status)), lex.finished if lex.finished is not None else lex.started)
                tree2.add(tab)
                for weid, rr in si.running.items():
                    ex = tree2.add(weid)
                    import rich.logging
                    handler = rich.logging.RichHandler()
                    for l in rr.tail:
                        ex.add(handler.render(record=l, traceback=None, message_renderable=rich.text.Text(l.message)))
            live.update(tree)
            time.sleep(.5)


#
# ns subcommands
#
app.add_typer(ns_app := typer.Typer(help='The nameserver: list its entries (default), or run one'), name='ns',)


@ns_app.callback(invoke_without_command=True)
def ns_default(ctx: typer.Context):
    # "ns" alone lists; the callback used to be the list command itself, so "ns <subcommand>" listed first
    if ctx.invoked_subcommand is None:
        list()


@ns_app.command()
def list():
    'List the entries of the nameserver.'
    import mupif.monitor
    print_json_data(mupif.monitor.nsInfo())


@ns_app.command('serve')
def ns_serve(host: str = typer.Option('127.0.0.1', help='address to listen on (the VPN address of the host, not 0.0.0.0)'),
             port: int = typer.Option(9090, help='port'),
             storage: typing.Optional[str] = typer.Option(None, help='Pyro storage of the entries, e.g. sql:/path/ns.sqlite (default: in memory)'),
             broadcast: bool = typer.Option(False, help='answer UDP broadcast lookups (on all interfaces)'),
             threads: int = typer.Option(500, help='most connections served at once (each open proxy holds one; Pyro\'s default is 80)')):
    '''
    Run a nameserver, with Pyro TLS if MUPIF_SSL_* are set.

    Unlike pyro5-ns, it takes its TLS configuration from MUPIF_SSL_* (as all MuPIF processes), trusting the
    deployment's CA only, and it serves each connection in a thread of its own. Every process of the platform
    keeps its nameserver connection open (servers, jobs, workflows, the scheduler, the monitor): with Pyro's
    default of 80 threads, the 81st was refused ("no free workers"); the pool grows up to --threads as needed.
    '''
    import Pyro5, Pyro5.nameserver
    import mupif.pyroutil
    # a multiplex server is held up by a client that connects and sends nothing
    Pyro5.config.SERVERTYPE = 'thread'
    Pyro5.config.THREADPOOL_SIZE = threads
    tls = mupif.pyroutil.tlsConfig()
    print(f'Nameserver on {host}:{port}, TLS {"on (" + tls.cert + ")" if tls else "off"}, storage {storage or "memory"}', flush=True)
    Pyro5.nameserver.start_ns_loop(host, port, enableBroadcast=broadcast, storage=storage)


#
# tls subcommands: the CA and certificates of a deployment (mupif.tlscerts)
#
app.add_typer(tls_app := typer.Typer(help='Certificates for Pyro TLS (MUPIF_SSL_*)'), name='tls')


@tls_app.command('ca')
def tls_ca(directory: str = typer.Argument(..., help='directory of the CA (ca.crt, ca.key)'),
           name: str = typer.Option('MuPIF deployment CA', help='common name of the CA'),
           days: int = typer.Option(3650, help='validity in days')):
    'Create the certificate authority of a deployment.'
    import mupif.tlscerts
    cert, key = mupif.tlscerts.makeCA(directory, name=name, days=days)
    print(f'CA certificate: {cert}\nCA key (keep it off the nodes): {key}')


@tls_app.command('issue')
def tls_issue(directory: str = typer.Argument(..., help='directory of the CA, where the certificate is written'),
              name: str = typer.Argument(..., help='name of the node (also the file name)'),
              host: typing.List[str] = typer.Option([], '--host', help='IP address or DNS name its daemons are reached at (repeat for more)'),
              days: int = typer.Option(825, help='validity in days'),
              ca: typing.Optional[str] = typer.Option(None, help='directory of the CA, if not DIRECTORY')):
    'Issue a certificate of a node (server and client authentication).'
    import mupif.tlscerts
    cert, key = mupif.tlscerts.issue(directory, name, host, days=days, caDir=ca)
    print(f'Certificate: {cert}\nKey: {key}\nOn the node: MUPIF_SSL_CERT={cert} MUPIF_SSL_KEY={key} MUPIF_SSL_CA={os.path.join(ca or directory, "ca.crt")}')


@tls_app.command('show')
def tls_show(cert: str = typer.Argument(..., help='PEM certificate')):
    'Show a certificate: subject, issuer, validity, hosts.'
    import mupif.tlscerts
    print_json_data(mupif.tlscerts.describe(cert))


def main():
    import sys
    if len(sys.argv) == 1:
        sys.argv.append('--help')
    app()


if __name__ == '__main__':
    main()

