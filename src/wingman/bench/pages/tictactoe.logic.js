/* Tic-tac-toe rules and the opponent (O). Pure: no DOM, loads under node for tests.

A board is an array of 9 strings, "" / "X" / "O", row by row. Difficulties: "random" picks any empty square;
"medium" wins if it can, else blocks X, else plays randomly; "perfect" plays a minimax-optimal move (ties broken
by the seeded rng), so it never loses.
*/
(function (root) {
  "use strict";

  const LINES = [[0, 1, 2], [3, 4, 5], [6, 7, 8], [0, 3, 6], [1, 4, 7], [2, 5, 8], [0, 4, 8], [2, 4, 6]];

  function outcome(board) {
    for (const [a, b, c] of LINES) {
      if (board[a] && board[a] === board[b] && board[a] === board[c]) return board[a];
    }
    return board.every((v) => v) ? "draw" : null;
  }

  const empties = (board) => board.map((v, i) => (v ? -1 : i)).filter((i) => i >= 0);

  function completingMove(board, mark) {
    for (const i of empties(board)) {
      const next = board.slice();
      next[i] = mark;
      if (outcome(next) === mark) return i;
    }
    return -1;
  }

  // Value for O: +10 - depth for an O win, depth - 10 for an X win, 0 for a draw.
  function minimax(board, toMove, depth) {
    const o = outcome(board);
    if (o === "O") return 10 - depth;
    if (o === "X") return depth - 10;
    if (o === "draw") return 0;
    let best = toMove === "O" ? -Infinity : Infinity;
    for (const i of empties(board)) {
      board[i] = toMove;
      const v = minimax(board, toMove === "O" ? "X" : "O", depth + 1);
      board[i] = "";
      best = toMove === "O" ? Math.max(best, v) : Math.min(best, v);
    }
    return best;
  }

  function bestMoves(board) {
    let best = -Infinity, moves = [];
    const b = board.slice();
    for (const i of empties(b)) {
      b[i] = "O";
      const v = minimax(b, "X", 1);
      b[i] = "";
      if (v > best) { best = v; moves = [i]; } else if (v === best) moves.push(i);
    }
    return moves;
  }

  function chooseMove(board, difficulty, rng) {
    const open = empties(board);
    if (!open.length) return -1;
    if (difficulty === "perfect") return rng.pick(bestMoves(board));
    if (difficulty === "medium") {
      const win = completingMove(board, "O");
      if (win >= 0) return win;
      const block = completingMove(board, "X");
      if (block >= 0) return block;
    }
    return rng.pick(open);
  }

  const api = { LINES, outcome, empties, completingMove, bestMoves, chooseMove };
  root.TicTacToe = api;
  if (typeof module === "object" && module.exports) module.exports = api;
})(typeof globalThis !== "undefined" ? globalThis : this);
