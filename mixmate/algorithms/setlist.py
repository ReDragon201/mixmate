"""Set generation: Greedy Search, Beam Search and a Dijkstra shortest path between two songs.

All three treat the library as a graph: every song is a node, and the edge
between two songs is weighted by how well they mix (key, tempo, energy).
"""
from __future__ import annotations

import heapq
from typing import Iterable, Optional

from mixmate.algorithms.harmony import compatibility_score
from mixmate.algorithms.narrative import Alignment, Curve, target_energy, time_progress
from mixmate.algorithms.scoring import (
    NARRATIVE_WEIGHT_PER_SONG, StepScore, artist_key, score_step, track_duration, track_energy, walk,
)
from mixmate.models.track import SetlistTrack, Track


class SetlistGenerator:
    """Build setlists using a compatibility graph plus an optional energy narrative.

    Both algorithms rank candidates with the same step score (mixmate.algorithms.scoring),
    so every choice can be explained with the exact numbers the algorithm used.
    """

    def generate(
        self,
        tracks: Iterable[Track],
        start_track: Optional[Track] = None,
        length: int = 10,
        narrative_curve: Optional[Curve] = None,
        target_duration_seconds: Optional[float] = None,
        fixed_prefix: Optional[list[Track]] = None,
    ) -> list[SetlistTrack]:
        """Greedy Search: at every slot take the candidate with the highest step score.

        ``fixed_prefix`` forces the first songs (used for "what if" comparisons).
        """
        pool = list(tracks)
        if not pool:
            return []
        length = min(max(1, length), len(pool))
        prefix = fixed_prefix or [self._pick_start(pool, start_track, narrative_curve, target_duration_seconds,
                                                   fallback=lambda track: abs(track.energy - 0.4))]
        steps = walk(prefix, length=length, narrative_curve=narrative_curve,
                     target_duration_seconds=target_duration_seconds)
        chosen = list(prefix)
        alignment = steps[-1].alignment
        artists = {artist_key(track) for track in chosen}
        elapsed = sum(track_duration(track) for track in chosen)
        used = {track.id for track in chosen}

        while len(chosen) < length:
            remaining = [track for track in pool if track.id not in used]
            if not remaining:
                break
            best: Optional[StepScore] = None
            for candidate in remaining:
                step = score_step(chosen[-1], candidate, position=len(chosen), length=length,
                                  elapsed_seconds=elapsed, alignment=alignment, artists=artists,
                                  narrative_curve=narrative_curve, target_duration_seconds=target_duration_seconds)
                if best is None or step.total > best.total:
                    best = step
            chosen.append(best.candidate)
            used.add(best.candidate.id)
            alignment = best.alignment
            artists = artists | {artist_key(best.candidate)}
            elapsed += track_duration(best.candidate)

        return self._as_setlist(chosen)

    def shortest_path(self, tracks: Iterable[Track], start: Track, end: Track) -> list[Track]:
        """Dijkstra shortest path over a graph weighted by incompatibility cost."""
        pool = list(tracks)
        if start not in pool or end not in pool:
            return []

        distance = {track.id: float("inf") for track in pool}
        previous: dict[int, Track] = {}
        distance[start.id] = 0.0
        queue: list[tuple[float, int, Track]] = [(0.0, start.id, start)]

        while queue:
            cost, _, node = heapq.heappop(queue)
            if cost > distance[node.id]:
                continue
            if node.id == end.id:
                break

            for neighbor in pool:
                if neighbor.id == node.id:
                    continue
                edge_cost = 100.0 - compatibility_score(node, neighbor)
                new_cost = cost + edge_cost
                if new_cost < distance[neighbor.id]:
                    distance[neighbor.id] = new_cost
                    previous[neighbor.id] = node
                    heapq.heappush(queue, (new_cost, neighbor.id, neighbor))

        if end.id not in previous and start.id != end.id:
            return []

        path = [end]
        while path[-1].id != start.id:
            path.append(previous[path[-1].id])
        path.reverse()
        return path

    def generate_beam_search(
        self,
        tracks: Iterable[Track],
        start_track: Optional[Track] = None,
        length: int = 10,
        beam_width: int = 20,
        narrative_curve: Optional[Curve] = None,
        target_duration_seconds: Optional[float] = None,
        fixed_prefix: Optional[list[Track]] = None,
    ) -> list[SetlistTrack]:
        """Beam Search: keep several promising partial setlists, not only the greedy winner.

        Unlike Greedy Search, each step expands many partial setlists. At every step only
        the best `beam_width` candidates are retained, so 50–100 track libraries remain
        bounded while the algorithm can recover from a locally good but globally weak choice.

        Partial sets are ranked by their *objective*:
            sum over songs of (transition + artist + duration points)
            + 0.8 × songs × energy-narrative alignment of the whole partial set.
        A branch that drifted off the narrative early keeps paying for it.

        ``fixed_prefix`` forces the first songs (used for "what if" comparisons).
        """
        pool = list(tracks)
        if not pool:
            return []
        length = min(max(1, length), len(pool))
        beam_width = max(1, min(beam_width, 50))

        prefix = fixed_prefix or [self._pick_start(pool, start_track, narrative_curve, target_duration_seconds,
                                                   fallback=lambda track: abs(track.energy_10 - 4))]
        steps = walk(prefix, length=length, narrative_curve=narrative_curve,
                     target_duration_seconds=target_duration_seconds)
        base = sum(step.transition_points + step.artist_points + step.duration_points for step in steps)
        beams: list[dict] = [{
            "base": base,
            "score": self.objective(base, steps[-1].alignment, len(prefix), narrative_curve),
            "tracks": list(prefix),
            "used_ids": {track.id for track in prefix},
            "artists": {artist_key(track) for track in prefix},
            "duration": sum(track_duration(track) for track in prefix),
            "alignment": steps[-1].alignment,
        }]

        while len(beams[0]["tracks"]) < length:
            if target_duration_seconds and beams[0]["duration"] >= target_duration_seconds:
                break
            expanded: list[dict] = []

            for beam in beams:
                remaining = [track for track in pool if track.id not in beam["used_ids"]]
                if not remaining:
                    continue
                position = len(beam["tracks"])

                # Rank candidates by their step score, then expand at most twice the beam
                # width. This prevents N * W * N permutation growth.
                scored = [score_step(beam["tracks"][-1], candidate, position=position, length=length,
                                     elapsed_seconds=beam["duration"], alignment=beam["alignment"],
                                     artists=beam["artists"], narrative_curve=narrative_curve,
                                     target_duration_seconds=target_duration_seconds)
                          for candidate in remaining]
                scored.sort(key=lambda step: step.total, reverse=True)
                for step in scored[: beam_width * 2]:
                    new_base = beam["base"] + step.transition_points + step.artist_points + step.duration_points
                    expanded.append({
                        "base": new_base,
                        "score": self.objective(new_base, step.alignment, position + 1, narrative_curve),
                        "tracks": beam["tracks"] + [step.candidate],
                        "used_ids": beam["used_ids"] | {step.candidate.id},
                        "artists": beam["artists"] | {artist_key(step.candidate)},
                        "duration": beam["duration"] + track_duration(step.candidate),
                        "alignment": step.alignment,
                    })

            if not expanded:
                break

            # Beam pruning: retain only the best partial setlists. This is what limits
            # work to beam_width instead of exploring every possible permutation.
            expanded.sort(key=lambda item: item["score"], reverse=True)
            beams = expanded[:beam_width]

        best = max(beams, key=lambda item: item["score"])
        return self._as_setlist(best["tracks"])

    @staticmethod
    def objective(base: float, alignment: Alignment, songs: int, narrative_curve: Optional[Curve]) -> float:
        """Beam Search's ranking value for a (partial) set."""
        if not narrative_curve:
            return base
        return base + NARRATIVE_WEIGHT_PER_SONG * songs * alignment.score

    @staticmethod
    def _as_setlist(tracks: list[Track]) -> list[SetlistTrack]:
        """Wrap a list of tracks as SetlistTrack objects (1-based position + compatibility with the song before).
        """
        return [SetlistTrack(track, position, 100.0 if position == 1 else compatibility_score(tracks[position - 2], track))
                for position, track in enumerate(tracks, start=1)]

    @staticmethod
    def _pick_start(pool: list[Track], start_track: Optional[Track], narrative_curve: Optional[Curve],
                    target_duration_seconds: Optional[float], fallback) -> Track:
        """Choose the opening song of a set.

        1. The song the user picked, if any.
        2. With a narrative: the song whose energy is closest to where the narrative
           starts (in minutes mode, the target at that song's midpoint).
        3. Otherwise the ``fallback`` rule supplied by the algorithm (a moderately
           low-energy opener).
        """
        if start_track in pool:
            return start_track
        if narrative_curve:
            # Open on the song whose energy best matches where the narrative begins.
            if target_duration_seconds:
                opening = lambda track: target_energy(
                    narrative_curve, time_progress(0.0, track_duration(track), target_duration_seconds))
            else:
                opening = lambda track: target_energy(narrative_curve, 0.0)
            return min(pool, key=lambda track: abs(track_energy(track) - opening(track)))
        return min(pool, key=fallback)
