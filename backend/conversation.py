from __future__ import annotations

from dataclasses import dataclass, field
from typing import Literal, TypedDict

from backend.schemas import ViewerComment


class ChatMessage(TypedDict):
    role: Literal["user", "assistant"]
    content: str


@dataclass(frozen=True)
class ConversationTurn:
    comments: tuple[ViewerComment, ...]
    director_input: str
    director_markdown: str
    host_input: str
    host_text: str


@dataclass
class LiveProductConversation:
    """商品生命周期内的 append-only Agent 会话。

    Committed turns are already published. Pending turns belong to prefetched
    segments and are visible to later planning, but can still be discarded
    when a timeline is invalidated before playback.
    """

    _turns: list[ConversationTurn] = field(default_factory=list)
    _pending_turns: dict[int, ConversationTurn] = field(default_factory=dict)
    _pending_comments: list[ViewerComment] = field(default_factory=list)
    _reserved_comments: dict[int, tuple[ViewerComment, ...]] = field(default_factory=dict)

    def add_comment(self, comment: ViewerComment) -> None:
        self._pending_comments.append(comment)

    def reserve_comments(self, generation_order: int) -> tuple[ViewerComment, ...]:
        comments = tuple(self._pending_comments)
        self._pending_comments.clear()
        self._reserved_comments[generation_order] = comments
        return comments

    def stage_turn(
        self,
        generation_order: int,
        *,
        director_input: str,
        director_markdown: str,
        host_input: str,
        host_text: str,
    ) -> ConversationTurn:
        comments = self._reserved_comments.pop(generation_order, ())
        turn = ConversationTurn(
            comments=comments,
            director_input=director_input.strip(),
            director_markdown=director_markdown.strip(),
            host_input=host_input.strip(),
            host_text=host_text.strip(),
        )
        self._pending_turns[generation_order] = turn
        return turn

    def commit_turn(self, generation_order: int) -> None:
        turn = self._pending_turns.pop(generation_order, None)
        if turn is not None:
            self._turns.append(turn)

    def discard_turn(self, generation_order: int) -> None:
        turn = self._pending_turns.pop(generation_order, None)
        reserved = self._reserved_comments.pop(generation_order, ())
        comments = list(reserved)
        if turn is not None:
            comments.extend(turn.comments)
        if comments:
            self._pending_comments = comments + self._pending_comments

    def discard_pending(self) -> None:
        comments: list[ViewerComment] = []
        for generation_order in sorted(self._pending_turns):
            comments.extend(self._pending_turns[generation_order].comments)
        for generation_order in sorted(self._reserved_comments):
            comments.extend(self._reserved_comments[generation_order])
        self._pending_turns.clear()
        self._reserved_comments.clear()
        self._pending_comments = comments + self._pending_comments

    def clear(self) -> None:
        self._turns.clear()
        self._pending_turns.clear()
        self._pending_comments.clear()
        self._reserved_comments.clear()

    def director_history(self) -> list[ChatMessage]:
        messages: list[ChatMessage] = []
        for turn in self._all_turns():
            messages.append({"role": "user", "content": turn.director_input})
            if turn.director_markdown:
                messages.append({"role": "assistant", "content": turn.director_markdown})
            if turn.host_text:
                messages.append({"role": "user", "content": format_host_reply(turn.host_text)})
        return messages

    def host_history(self) -> list[ChatMessage]:
        messages: list[ChatMessage] = []
        for turn in self._all_turns():
            messages.append({"role": "user", "content": turn.host_input})
            if turn.host_text:
                messages.append({"role": "assistant", "content": turn.host_text})
        return messages

    def turn_count(self) -> int:
        return len(self._turns) + len(self._pending_turns)

    def committed_turns(self) -> list[ConversationTurn]:
        return list(self._turns)

    def _all_turns(self) -> list[ConversationTurn]:
        return self._turns + [self._pending_turns[key] for key in sorted(self._pending_turns)]


def format_comments(comments: tuple[ViewerComment, ...] | list[ViewerComment]) -> str:
    if not comments:
        return "无"
    return "\n".join(f"- {comment.user}：{comment.text}" for comment in comments)


def format_host_reply(host_text: str) -> str:
    return f"## 主播本轮回复\n\n{host_text}"
