# -*- coding: utf-8 -*-

from __future__ import print_function, unicode_literals

import math
import re
import subprocess
import time
import os
import sys
import shogi
from shogi import CSA
from shogi import Move

GAME_RESULTS = (CSA.WIN, CSA.LOSE, CSA.DRAW, CSA.CENSORED, CSA.CHUDAN)

class CSAUSIBrdige:
    if not hasattr(sys.stdout, 'buffer'):
        import locale
        import codecs
        sys.stdout = codecs.getwriter(locale.getpreferredencoding())(sys.stdout)

    def __init__(self, usi_engine_path):
        self.proc = subprocess.Popen(usi_engine_path,
                                     bufsize=0,
                                     shell=False,
                                     stdin=subprocess.PIPE,
                                     stdout=subprocess.PIPE,
                                     stderr=subprocess.PIPE,
                                     )
        self.write_usi("usi\n")
        while True:
            output = self.read_usi_line()
            if output.rstrip() == "usiok":
                break
        usi_options_path = './usioptions.txt'
        if os.path.exists(usi_options_path):
            with open(usi_options_path, "r") as options:
                for line in options:
                    self.write_usi(line)
        self.write_usi("isready\n")
        while True:
            output = self.read_usi_line()
            if output.rstrip() == "readyok":
                break

    def connect(self, host_name, user_name, password):
        print("CONNECTING...")
        self.csa = CSA.TCPProtocol(host_name, 4081)
        self.csa.login(user_name, password)
        print("CONNECTED")

    node_re = re.compile(r"nodes +([0-9]+)")
    cp_re = re.compile(r"cp +(\-?[0-9]+)")
    ponder_re = re.compile(r"ponder +([0-9a-zA-Z\*\+]+)")
    bestmove_re = re.compile(r"bestmove +([0-9a-zA-Z\*\+]+)")

    def game(self, log = None):
        moves = []
        btime = 900000
        wtime = 900000
        byoyomi = 10000
        time_increment = 0
        print("WAITING FOR MATCHING...")
        game_summary = self.csa.wait_match()
        print("MATCHED")
        start_sfen = game_summary['summary']['sfen']
        my_color = game_summary['my_color']
        time_summary = game_summary['summary']['time']
        if time_summary != None:
            if time_summary.get('Total_Time') != None:
                btime = int(time_summary['Total_Time']) * 1000
                wtime = btime
            # Without a Byoyomi line the game has no byoyomi, so the default
            # of 10 seconds would make the engine overspend.
            byoyomi = int(time_summary.get('Byoyomi', 0)) * 1000
            if time_summary.get('Increment') != None:
                time_increment = int(time_summary['Increment']) * 1000
        board = shogi.Board(start_sfen)
        used = [0.0, 0.0]
        for move in game_summary['summary']['moves']:
            used[move['color']] += float(move['spend_time'])
            if move['color'] == 0:
                btime += time_increment - float(move['spend_time']) * 1000
            else:
                wtime += time_increment - float(move['spend_time']) * 1000
            board.push(shogi.Move.from_usi(move['usi']))
        self.csa.agree()
        self.write_usi("usinewgame\n")
        ponder = None
        ponder_hit = None
        self.pondering = False
        while True:
            print(board)
            if my_color == 0:
                print('B(self):', btime / 1000, 'W:', wtime / 1000,
                      'Used B(self):', used[0], 'W:', used[1])
            else:
                print('B:', btime / 1000, 'W(self):', wtime / 1000,
                      'Used B:', used[0], 'W(self):', used[1])

            if board.turn == my_color:
                turn_start = time.time()
                nodes = 0
                cp = 0
                ponder = None
                bestmove = None
                if ponder_hit == None:
                    if len(moves) == 0:
                        self.write_usi("position sfen {0}\n".format(start_sfen))
                    else:
                        self.write_usi("position sfen {0} moves {1}\n".format(start_sfen, " ".join(moves)))
                    self.write_usi("go {0}\n".format(
                        self.time_args(btime, wtime, byoyomi, time_increment)))
                while True:
                    output = self.read_usi_line()
                    if output[0:5] == "info ":
                        match = self.node_re.search(output)
                        if match != None:
                            nodes = int(match.group(1))
                        match = self.cp_re.search(output)
                        if match != None:
                            cp = int(match.group(1))
                    if output[0:9] == "bestmove ":
                        match = self.ponder_re.search(output)
                        if match != None:
                            ponder = match.group(1)
                        if output[0:12] == "bestmove win":
                            self.csa.declare_win()
                            self.wait_game_result(board, log)
                            return
                        if output[0:15] == "bestmove resign":
                            self.csa.resign()
                            self.wait_game_result(board, log)
                            return
                        match = self.bestmove_re.search(output)
                        if match != None:
                            bestmove = match.group(1)
                            break
                if bestmove != None:
                    next_move = Move.from_usi(bestmove)
                    board.push(next_move)
                    moves.append(bestmove)
                    if ponder != None:
                        self.write_usi("position sfen {0} moves {1} {2}\n".format(
                            start_sfen,
                            ' '.join(moves),
                            ponder
                        ))
                        # The server has not yet reported the time spent on
                        # this move, so it is estimated, rounded up as margin.
                        estimated_spend = int(math.ceil(time.time() - turn_start)) * 1000
                        ponder_btime = btime
                        ponder_wtime = wtime
                        if my_color == 0:
                            ponder_btime = max(0, btime + time_increment - estimated_spend)
                        else:
                            ponder_wtime = max(0, wtime + time_increment - estimated_spend)
                        self.write_usi("go ponder {0}\n".format(
                            self.time_args(ponder_btime, ponder_wtime, byoyomi, time_increment)))
                        self.pondering = True
                    if my_color != 0:
                        cp = -cp
                    comment = "\'* {0}".format(cp)
                    if ponder != None:
                        comment = comment + " {0}".format(Move.from_usi(ponder))
                    comment = comment + " #{0}".format(nodes)
                    line = self.csa.move(board.pieces[next_move.to_square], my_color, next_move, comment)
                    while True:
                        if line[0] == '+' or line[0] == '-':
                            (turn, usi, spend_time, message) = self.csa.parse_server_message(line, board)
                            used[my_color] += spend_time
                            if my_color == 0:
                                btime = max(0, btime + time_increment - int(spend_time * 1000))
                            else:
                                wtime = max(0, wtime + time_increment - int(spend_time * 1000))
                            self.show_and_log("SELF MOVE: {0}{1},T{2},{3},USED{4}".format("+" if turn == 0 else "-",
                                                                                          next_move,
                                                                                          spend_time,
                                                                                          comment,
                                                                                          used[my_color],
                                                                                          ),
                                              log)
                            break
                        self.show_and_log("MESSAGE: {0}".format(line),
                                          log)
                        if line[0] in ['#', '%']:
                            message = self.csa.parse_server_message(line, board)[3]
                            if message in GAME_RESULTS:
                                self.end_engine_game(message)
                                return
                        line = self.csa.read_line()
            else:
                ponder_hit = None
                (turn, usi, spend_time, message) = self.csa.wait_server_message(board)
                if message is not None:
                    self.show_and_log("MESSAGE: {0}".format(CSA.SERVER_MESSAGE_SYMBOLS[message]),
                                      log)
                    if message in GAME_RESULTS:
                        self.end_engine_game(message)
                        return
                else:
                    if turn != board.turn:
                        raise ValueError("Invalid turn")
                    used[turn] += spend_time
                    if my_color == 1:
                        btime = max(0, btime + time_increment - int(spend_time * 1000))
                    else:
                        wtime = max(0, wtime + time_increment - int(spend_time * 1000))
                    move = shogi.Move.from_usi(usi)
                    self.show_and_log("OPPONENT MOVE: {0}{1},T{2},USED{3}".format("+" if turn == 0 else "-",
                                                                                  move,
                                                                                  spend_time,
                                                                                  used[turn],
                                                                          ),
                                      log)
                    if ponder != None:
                        if ponder != usi:
                            self.stop_pondering()
                        else:
                            self.write_usi("ponderhit\n")
                            self.pondering = False
                            ponder_hit = True
                    board.push(move)
                    moves.append(usi)

    def time_args(self, btime, wtime, byoyomi, increment):
        if increment > 0:
            return "btime {0} wtime {1} binc {2} winc {2}".format(btime, wtime, increment)
        return "btime {0} wtime {1} byoyomi {2}".format(btime, wtime, byoyomi)

    def stop_pondering(self):
        self.write_usi("stop\n")
        while True:
            output = self.read_usi_line()
            if output[0:9] == "bestmove ":
                break
        self.pondering = False

    def end_engine_game(self, message):
        if self.pondering:
            self.stop_pondering()
        if message == CSA.WIN:
            result = "win"
        elif message == CSA.LOSE:
            result = "lose"
        else:
            result = "draw"
        self.write_usi("gameover {0}\n".format(result))

    def wait_game_result(self, board, log):
        while True:
            line = self.csa.read_line()
            self.show_and_log("MESSAGE: {0}".format(line), log)
            if line[0] in ['#', '%']:
                message = self.csa.parse_server_message(line, board)[3]
                if message in GAME_RESULTS:
                    self.end_engine_game(message)
                    return

    def write_usi(self, str):
        self.proc.stdin.write(str.encode("utf-8"))
        print("USI> ", str.rstrip())

    def read_usi_line(self):
        line = self.proc.stdout.readline().decode("utf-8")
        print("USI< ", line.rstrip())
        return line

    def close_engine(self):
        # Runs on errors too, so that an engine holding gigabytes of hash does
        # not outlive the bridge and block the next start.
        try:
            self.write_usi("quit\n")
            self.proc.wait(timeout=10)
        except Exception:
            self.proc.kill()

    def show_and_log(self, str, log):
        print(str)
        if log is not None:
            log.write("{0}\n".format(str))

if __name__ == '__main__':
    argc = len(sys.argv)
    if argc != 5:
        print('Usage: {0} usi_engine host_name user_name password'.format(sys.argv[0]))
        sys.exit(1)
    bridge = CSAUSIBrdige(sys.argv[1])
    try:
        bridge.connect(sys.argv[2], sys.argv[3], sys.argv[4])
        with open("log.txt", "w") as log:
            bridge.game(log)
    finally:
        bridge.close_engine()
