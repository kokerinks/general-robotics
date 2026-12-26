from benchmark import latency


def test_measures_every_route(monkeypatch, capsys):
    arguments = ["latency", "--sessions", "2", "--messages", "20", "--rate", "50"]
    monkeypatch.setattr("sys.argv", arguments)
    latency.main()
    output = capsys.readouterr().out
    for route in latency.ROUTES.values():
        assert f"| 2 | {route} |" in output
