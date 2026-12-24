"""횡단면 순위 틸트 시뮬레이션 — 정기 리밸런스 + 측정 회전율 비용.

swing-it ``engine/sim_crosssectional.py`` 를 **수치 동일**로 옮겼다(루프·기본값 그대로).
원래 PEAD 전략에서 뽑아낸 회계(``t+1`` 진입, ADV 하한, 회전율 비용, 대차 비용, 롱온리
초과수익)라, 다른 횡단면 실험이 그걸 다시 유도하지 않고 재사용하게 하려는 것이다.

모든 입력은 ``code × date`` numpy 패널이고 ``dates`` 는 열 라벨 목록이다(반환 ``periods``
프레임의 ``date`` 열에 그대로 실린다). DataFrame → 패널 변환은 :mod:`.panels` 참고.

기본값(``start_index=130``·``adv_floor`` 등)은 swing-it 연구 수치에 고정돼 있다 —
바꾸면 swing-it 의 발표 수치가 조용히 달라지므로 그대로 둔다.
"""

from __future__ import annotations

import numpy as np
import pandas as pd
from numpy.lib.stride_tricks import sliding_window_view

from .._jit import njit
from ..stats.metrics import newey_west_t, summarize_periods
from ..stats.schemas import PeriodSummary
from .schemas import RankICRegime, RankICResult

__all__ = ["rank_ic", "rank_tilt_backtest", "staggered_tranche_backtest"]

# 첫 리밸런스·IC 날짜 열 기본값 — swing-it 연구 수치에 고정(세 함수 공통)
_DEFAULT_START_INDEX = 130
# 평균 거래대금(ADV) 창 길이(거래일) 기본값 — 세 함수 공통
_DEFAULT_ADV_WINDOW = 20
# rank_ic 가 그날 IC 를 계산하는 최소 적격 종목 수(미만이면 그날을 건너뛴다)
_MIN_IC_NAMES = 20


@njit
def _ffill_axis1_nb(C: np.ndarray) -> np.ndarray:
    """행마다 열 방향으로 마지막 관측값을 앞으로 채운다(NaN 건너뜀).

    Args:
        C: ``code × date`` 패널.

    Returns:
        같은 모양의 float64 패널. 첫 관측 전은 NaN.
    """
    nC, nD = C.shape
    out = np.empty((nC, nD), dtype=np.float64)
    for i in range(nC):
        last = np.nan
        for j in range(nD):
            v = C[i, j]
            if not np.isnan(v):
                last = v
            out[i, j] = last
    return out


#: ``_trailing_adv`` 가 한 번에 nanmean 하는 종목 수. nanmean 은 창 뷰 전체를 복사하므로
#: 통째로 하면 전 종목 패널에서 N×D×w×8B(≈1.5GB)가 한꺼번에 잡힌다. 128 종목이면 ≈75MB.
_ADV_ROW_CHUNK = 128


def _trailing_adv(V: np.ndarray, nD: int, adv_window: int, like: np.ndarray) -> np.ndarray:
    """``t`` 직전 ``adv_window`` 일 평균 거래대금 패널(당일 제외).

    Args:
        V: ``code × date`` 거래대금 패널.
        nD: 날짜 수.
        adv_window: 평균 창(거래일 수).
        like: 결과 모양·dtype 을 따를 패널.

    Returns:
        ``like`` 와 같은 모양의 ADV 패널. 앞 ``adv_window`` 열은 NaN.
    """
    adv = np.full_like(like, np.nan)
    if adv_window > 0 and nD > adv_window:
        # 행(종목)마다 독립인 축소라 행 단위로 나눠도 합산 순서가 같다 — 결과는 비트 동일.
        src = V[:, : nD - 1]
        for r0 in range(0, src.shape[0], _ADV_ROW_CHUNK):
            r1 = r0 + _ADV_ROW_CHUNK
            w = sliding_window_view(src[r0:r1], adv_window, axis=1)
            adv[r0:r1, adv_window:nD] = np.nanmean(w, axis=2)
    return adv


def _adv_column(V: np.ndarray, t: int, adv_window: int, like: np.ndarray) -> np.ndarray:
    """:func:`_trailing_adv` 의 ``t`` 열만 — 리밸런스일 몇십 개에 전체 패널을 만들지 않는다.

    같은 모양의 창 뷰를 줄여 합산 순서가 같다(비트 동일).

    Args:
        V: ``code × date`` 거래대금 패널.
        t: 열 인덱스(0 이상).
        adv_window: 평균 창(거래일 수).
        like: 결과 dtype 을 따를 패널.

    Returns:
        종목별 ADV. 창이 안 차면 NaN.
    """
    out = np.full_like(like[:, 0], np.nan)
    if 0 < adv_window <= t:
        w = sliding_window_view(V[:, t - adv_window : t], adv_window, axis=1)
        out[:] = np.nanmean(w, axis=2)[:, 0]
    return out


def _delisting_fill(
    ret: np.ndarray, C: np.ndarray, C_ff: np.ndarray, t0: int, t1: int
) -> np.ndarray:
    """보유 중 폐지 종목(진입 ``t0`` 가격 있음·청산 ``t1`` 없음) 수익을 마지막 관측 종가로 채운다.

    Args:
        ret: ``C[:, t1] / C[:, t0] - 1`` 수익률 배열(제자리에서 고친다).
        C: ``code × date`` 가격 패널.
        C_ff: ``C`` 를 행 방향 forward-fill 한 패널.
        t0: 진입 열 인덱스.
        t1: 청산 열 인덱스.

    Returns:
        고친 ``ret``.
    """
    gone = np.isfinite(C[:, t0]) & ~np.isfinite(C[:, t1])
    ret[gone] = C_ff[gone, t1] / C[gone, t0] - 1.0
    return ret


def rank_tilt_backtest(
    close: np.ndarray,
    trade_value: np.ndarray,
    signal: np.ndarray,
    dates: list,
    *,
    horizon: int = 40,
    adv_floor: float = 5000.0,
    adv_window: int = _DEFAULT_ADV_WINDOW,
    cost_one_way: float = 0.0023,
    min_names: int = 30,
    start_index: int = _DEFAULT_START_INDEX,
    fresh_days: int = 0,
    long_only: bool = False,
    borrow_cost_annual: float = 0.0,
    top_n: int = 0,
    age: np.ndarray | None = None,
    delisting_exit: bool = False,
    flat_on_skip: bool = False,
) -> tuple[pd.DataFrame, PeriodSummary]:
    """순위 가중 달러중립(또는 롱온리 초과수익) 북, 측정 비용 차감.

    ``horizon`` 거래일마다 리밸런스한다. ``t`` 시점 신호로 ``t+1`` 종가 진입(같은 종가
    look-ahead 방지), ``t+1+horizon`` 종가 청산. ADV 는 ``t`` 직전 ``adv_window`` 일
    평균(당일 제외).

    Args:
        close: ``code × date`` 가격 패널(상류에서 abs).
        trade_value: ``code × date`` 거래대금 패널(``adv_floor`` 와 같은 단위).
        signal: ``code × date`` 신호 패널.
        dates: 패널 열에 맞춘 날짜 라벨.
        horizon: 리밸런스 간격이자 보유 기간(거래일).
        adv_floor: ADV 하한. 0 이하면 끈다.
        adv_window: ADV 평균 창(거래일).
        cost_one_way: 편도 비용률(회전율에 곱한다).
        min_names: 리밸런스에 필요한 최소 적격 종목 수.
        start_index: 첫 리밸런스 열 인덱스.
        fresh_days: 0 보다 크면 공시 경과일이 이 이하인 신호만 쓴다.
        long_only: 참이면 상위 틸트(또는 ``top_n`` 동일가중) 롱북의 **적격 유니버스 대비
            초과수익**. 공매도가 막힌 경우의 구현 가능한 형태.
        borrow_cost_annual: 달러중립일 때 숏 총액에 물리는 연 대차비용.
        top_n: ``long_only`` 일 때 0 보다 크면 상위 N 동일가중.
        age: ``code × date`` 공시 경과일 패널; ``fresh_days>0`` 일 때만 본다.
            ``None`` → 전부 NaN(신선도 게이트 없음).
        delisting_exit: 보유 중 상장폐지된 종목을 어떻게 셀지.

            기본 ``False`` 는 기존 동작이다: 적격 집합이 ``isfinite(t+1 → t+1+horizon 수익)`` 이라
            보유 기간 안에 폐지(청산일 종가 NaN)된 종목을 **리밸런스일 뒤 정보로** 북·벤치에서 뺀다
            — 생존 편향(AUDIT M3). ``True`` 면 진입가는 있는데 청산가가 없는 종목을 마지막 관측
            종가(정리매매 종료가)로 청산한 것으로 보고 북·벤치에 남긴다
            (:func:`staggered_tranche_backtest` 의 같은 이름 옵션과 같은 규칙).
        flat_on_skip: 적격 종목이 ``min_names`` 미만인 리밸런스를 어떻게 셀지.

            기본 ``False`` 는 기존 동작이다: 행 없이 건너뛰고 직전 북을 그대로 둔다 — 그 기간의
            손익도, 청산·재진입 비용도 잡히지 않는다. ``True`` 면 북을 비운 것으로 보고 청산
            회전율만 물린 행(``gross=0``)을 넣는다(첫 진입 전에는 넣지 않는다).

    Returns:
        ``(periods, summary)`` — periods 열은 ``date, gross, turnover, net``,
        summary 는 :func:`~krx_quant_core.stats.metrics.summarize_periods` 결과.
    """
    C = close
    V = trade_value
    yoy = signal
    if age is None:
        age = np.full_like(yoy, np.nan)
    nD = len(dates)

    # 폐지 청산가: 각 시점까지의 마지막 관측 종가. 꺼져 있으면 안 만든다(기본 경로 그대로).
    C_ff = _ffill_axis1_nb(np.asarray(C, dtype=np.float64)) if delisting_exit else None

    def fwd(t: int, h: int) -> np.ndarray:
        """``t`` 종가 → ``t+h`` 종가 수익률. 범위를 넘으면 NaN.

        Args:
            t: 진입 열 인덱스.
            h: 보유 거래일 수.

        Returns:
            종목별 수익률 배열. ``delisting_exit`` 면 보유 중 폐지 종목은 마지막 관측 종가로 청산.
        """
        if t + h >= nD:
            return np.full(C.shape[0], np.nan)
        r = C[:, t + h] / C[:, t] - 1.0
        if C_ff is not None:
            r = _delisting_fill(r, C, C_ff, t, t + h)
        return r

    rows: list[dict] = []
    prev_w = np.zeros(C.shape[0])
    t = start_index
    while t < nD - horizon - 1:
        sig = yoy[:, t].copy()
        if fresh_days > 0:
            sig = np.where(age[:, t] <= fresh_days, sig, np.nan)
        ok = np.isfinite(sig)
        ret = fwd(t + 1, horizon)  # t+1 진입 — 같은 종가 look-ahead 방지
        ok &= np.isfinite(ret)
        if adv_floor > 0:
            ok &= _adv_column(V, t, adv_window, C) >= adv_floor
        if ok.sum() < min_names:
            if flat_on_skip and rows:
                closing = float(np.abs(prev_w).sum())
                rows.append({"date": dates[t], "gross": 0.0, "turnover": closing,
                             "net": -closing * cost_one_way})
                prev_w = np.zeros(C.shape[0])
            t += horizon
            continue
        idx = np.where(ok)[0]
        pct = pd.Series(sig[ok]).rank(pct=True).to_numpy()
        w = np.zeros(C.shape[0])
        if long_only:
            if top_n > 0:
                # 집중 동일가중 top-N: 적고 큰 비대칭 베팅(낮은 승률·높은 손익비).
                sel = idx[np.argsort(-sig[ok])[:top_n]]
                w[sel] = 1.0 / len(sel)
            else:
                lw = np.clip(pct - 0.5, 0, None)  # 북 전체 순위 틸트
                w[idx] = lw / lw.sum() if lw.sum() > 0 else 0.0
            bench = float(np.nanmean(ret[idx]))
            gross = float(np.nansum(w * np.nan_to_num(ret))) - bench
            short_gross = 0.0
        else:
            w[idx] = (pct - 0.5) / np.abs(pct - 0.5).sum()  # 달러중립, 총노출=1
            gross = float(np.nansum(w * np.nan_to_num(ret)))
            short_gross = float(np.abs(w[w < 0]).sum())  # 중립북이면 ~0.5
        turnover = float(np.abs(w - prev_w).sum())
        borrow = borrow_cost_annual * (horizon / 252.0) * short_gross
        rows.append({"date": dates[t], "gross": gross, "turnover": turnover,
                     "net": gross - turnover * cost_one_way - borrow})
        prev_w = w
        t += horizon

    periods = pd.DataFrame(rows)
    return periods, summarize_periods(periods, horizon)


def staggered_tranche_backtest(
    close: np.ndarray,
    trade_value: np.ndarray,
    signal: np.ndarray,
    dates: list,
    *,
    horizon: int = 60,
    step: int = 20,
    top_n: int = 40,
    adv_floor: float = 20000.0,
    adv_window: int = _DEFAULT_ADV_WINDOW,
    start_index: int = _DEFAULT_START_INDEX,
    min_names: int = 20,
    cap_array: np.ndarray | None = None,
    cap_rank: tuple[int, int] | None = None,
    delisting_exit: bool = False,
    entry_lag: int = 0,
) -> tuple[pd.DataFrame, PeriodSummary]:
    """분할 진입 롱온리 초과수익 — ``horizon // step`` 개 트랜치를 겹쳐 보유.

    ``step`` 일마다 새 트랜치를 top-N 으로 짜고, 지난 트랜치들(``t - k·step``)의 북을 함께
    든다. 각 구간 수익은 트랜치별 북 평균 − 적격 유니버스 평균(벤치)의 평균이고, 회전율은
    ``1/n_tranches`` 로 고정 보고한다(이 함수는 비용을 떼지 않는다 — ``net == gross``).

    Args:
        close: ``code × date`` 가격 패널(상류에서 abs).
        trade_value: ``code × date`` 거래대금 패널(``adv_floor`` 와 같은 단위).
        signal: ``code × date`` 신호 패널.
        dates: 패널 열에 맞춘 날짜 라벨.
        horizon: 트랜치 보유 기간(거래일).
        step: 새 트랜치 간격(거래일).
        top_n: 트랜치마다 고르는 상위 종목 수.
        adv_floor: ADV 하한.
        adv_window: ADV 평균 창(거래일).
        start_index: 첫 구간 열 인덱스.
        min_names: 필요한 최소 적격 종목 수.
        cap_array: ``code × date`` 시가총액 패널 또는 ``None``.
        cap_rank: ``(lo, hi)`` 시총 순위 구간으로 유니버스 제한(``cap_array`` 와 함께).
        delisting_exit: 보유 중 상장폐지된 종목의 손실을 반영할지.

            기본 ``False`` 는 기존 동작이다: 폐지 후 가격이 NaN 이 되고 ``np.nanmean`` 이
            그 종목을 **조용히 빼버린다** — 북과 벤치마크 양쪽을 낙관 쪽으로 왜곡한다.
            ``True`` 면 마지막 관측 종가(정리매매 종료가)로 청산한 것으로 본다. 한국 시장은
            폐지 전 정리매매(보통 7거래일)가 있어 임의 상수(-30% 등)보다 데이터에 충실하다.
            다만 정리매매 자체를 못 판 경우는 반영되지 않으므로 이 역시 낙관 쪽 하한이다.
        entry_lag: 신호일 ``t`` 뒤 몇 거래일 종가에 진입할지.

            기본 ``0`` 은 기존 동작이다: 구간 수익이 ``C[t+step] / C[t]`` 라 신호 ``t`` 열이
            ``t`` 종가를 쓰면 같은 종가 look-ahead 다(AUDIT M4). ``1`` 이면
            :func:`rank_tilt_backtest` 처럼 ``t+1`` 종가 진입·``t+1+step`` 종가 청산이다.
            적격 집합·북은 그대로 ``t`` 정보로 짜고, 루프는 ``nD - step - 1 - entry_lag``
            앞에서 멈춘다. 음수면 ``ValueError``.

    Returns:
        ``(periods, summary)`` — periods 열은 ``date, gross, turnover, net, book, bench,
        n_universe``. book/bench 를 함께 남기는 건 초과수익이 전략 개선인지 벤치 악화인지
        가르기 위해서다(생존편향 같은 유니버스 변경에서 결론을 뒤집는다).
    """
    if entry_lag < 0:
        raise ValueError(f"entry_lag must be >= 0, got {entry_lag}")
    C = close
    V = trade_value
    sig_m = signal
    nD = len(dates)
    n_tranches = max(1, horizon // step)
    capm = cap_array

    # 폐지 청산가: 각 시점까지의 마지막 관측 종가(행 방향 forward-fill). 꺼져 있으면 안 만든다.
    C_ff = _ffill_axis1_nb(np.asarray(C, dtype=np.float64)) if delisting_exit else None

    # eligible/book 은 t 의 순수함수라 메모이즈해도 숫자가 안 바뀐다. 스태거링이 지난
    # 리밸런스일을 다시 부르므로, 캐시가 없으면 같은 날 전유니버스 스캔이 트랜치 수만큼 반복된다.
    _elig_cache: dict[int, np.ndarray] = {}
    _book_cache: dict[int, np.ndarray | None] = {}

    def eligible(t: int) -> np.ndarray:
        """``t`` 시점 적격 유니버스 마스크(메모이즈).

        Args:
            t: 열 인덱스.

        Returns:
            종목별 bool 마스크.
        """
        cached = _elig_cache.get(t)
        if cached is not None:
            return cached
        ok = np.isfinite(sig_m[:, t]) & (_adv_column(V, t, adv_window, C) >= adv_floor)
        if capm is not None and cap_rank is not None:
            liq = np.where(ok & np.isfinite(capm[:, t]))[0]
            order = liq[np.argsort(-capm[liq, t])]  # 시총 내림차순
            tier = order[cap_rank[0]:cap_rank[1]]
            mask = np.zeros(C.shape[0], bool)
            mask[tier] = True
            ok = ok & mask
        _elig_cache[t] = ok
        return ok

    def book(t: int) -> np.ndarray | None:
        """``t`` 시점 신호 상위 ``top_n`` 종목 인덱스(메모이즈).

        Args:
            t: 열 인덱스.

        Returns:
            종목 인덱스 배열. ``t`` 가 음수이거나 적격 종목이 ``min_names`` 미만이면 None.
        """
        # t − k·step 이 음수면 numpy 음수 인덱스가 패널 **끝**(미래) 신호를 읽는다 — 트랜치 없음.
        # start_index ≥ (n_tranches−1)·step 인 입력(기본값 포함)의 출력은 그대로다.
        if t < 0:
            return None
        if t in _book_cache:
            return _book_cache[t]
        ok = eligible(t)
        if ok.sum() < min_names:
            _book_cache[t] = None
            return None
        idx = np.where(ok)[0]
        out = idx[np.argsort(-sig_m[idx, t])[:top_n]]
        _book_cache[t] = out
        return out

    rows: list[dict] = []
    for t in range(start_index, nD - step - 1 - entry_lag, step):
        uni = np.where(eligible(t))[0]
        if uni.size < min_names:
            continue
        e0 = t + entry_lag  # 진입 열 — 기본 0 이면 신호일 종가(기존 수치)
        ret = C[:, e0 + step] / C[:, e0] - 1.0
        if C_ff is not None:
            # 진입 시점엔 가격이 있었는데 청산 시점에 없는 종목 = 보유 중 상장폐지.
            ret = _delisting_fill(ret, C, C_ff, e0, e0 + step)
        bench = float(np.nanmean(ret[uni]))
        tranche_excess, tranche_book = [], []
        for k in range(n_tranches):
            b = book(t - k * step)
            if b is not None:
                book_ret = float(np.nanmean(ret[b]))
                tranche_book.append(book_ret)
                tranche_excess.append(book_ret - bench)
        if tranche_excess:
            rows.append({"date": dates[t], "gross": float(np.mean(tranche_excess)),
                         "turnover": 1.0 / n_tranches, "net": float(np.mean(tranche_excess)),
                         "book": float(np.mean(tranche_book)), "bench": bench,
                         "n_universe": int(uni.size)})
    periods = pd.DataFrame(rows)
    return periods, summarize_periods(periods, step)


def rank_ic(
    close: np.ndarray,
    trade_value: np.ndarray,
    signal: np.ndarray,
    dates: list,
    *,
    horizon: int = 40,
    adv_floor: float = 5000.0,
    adv_window: int = _DEFAULT_ADV_WINDOW,
    start_index: int = _DEFAULT_START_INDEX,
    fresh_days: int = 0,
    n_regimes: int = 4,
    age: np.ndarray | None = None,
    return_series: bool = False,
    delisting_exit: bool = False,
) -> RankICResult:
    """신호 vs 선행수익의 일별 횡단면 순위 IC + Newey-West t + 국면별 분해.

    적격 종목이 20개 미만인 날은 건너뛴다. HAC lag = ``horizon`` (겹치는 선행수익 보정).
    ``dates`` 라벨의 앞 7자(``YYYY-MM``)가 국면 start/end 로 실린다.

    ``return_series=True`` 면 일별 IC 열(``"ic"``, ndarray)과 그 날짜(``"ic_dates"``)를 덧붙인다
    — :mod:`krx_quant_core.stats.ic` 가 쓰는 선택 키다. 기본(``False``)의 반환 키·값은 그대로다.

    Args:
        close: ``code × date`` 가격 패널.
        trade_value: ``code × date`` 거래대금 패널.
        signal: ``code × date`` 신호 패널.
        dates: 패널 열에 맞춘 날짜 라벨.
        horizon: 선행수익 기간(거래일)이자 HAC lag.
        adv_floor: ADV 하한. 0 이하면 끈다.
        adv_window: ADV 평균 창(거래일).
        start_index: 첫 계산 열 인덱스.
        fresh_days: 0 보다 크면 공시 경과일이 이 이하인 신호만 쓴다.
        n_regimes: 국면 분할 수.
        age: ``code × date`` 공시 경과일 패널. None 이면 전부 NaN.
        return_series: 참이면 일별 IC 열과 날짜를 덧붙인다.
        delisting_exit: :func:`rank_tilt_backtest` 의 같은 이름 옵션과 같다. 기본 ``False`` 는
            선행수익이 NaN 인(기간 안에 폐지된) 종목을 그날 IC 에서 뺀다(생존 편향, AUDIT M3).
            ``True`` 면 마지막 관측 종가로 청산한 수익으로 남긴다.

    Returns:
        ``{"ic_mean", "ic_nw_t", "n_days", "frac_positive", "regimes"}``
        (+ ``"ic"``, ``"ic_dates"`` when ``return_series``).
    """
    C = close
    V = trade_value
    yoy = signal
    if age is None:
        age = np.full_like(yoy, np.nan)
    nD = len(dates)
    adv = _trailing_adv(V, nD, adv_window, C) if adv_floor > 0 else None
    C_ff = _ffill_axis1_nb(np.asarray(C, dtype=np.float64)) if delisting_exit else None

    ics: list[float] = []
    ic_dates: list[str] = []
    for t in range(start_index, nD - horizon - 1):
        sig = yoy[:, t].copy()
        if fresh_days > 0:
            sig = np.where(age[:, t] <= fresh_days, sig, np.nan)
        ok = np.isfinite(sig)
        if adv is not None:
            ok &= adv[:, t] >= adv_floor
        ret = C[:, t + 1 + horizon] / C[:, t + 1] - 1.0
        if C_ff is not None:
            ret = _delisting_fill(ret, C, C_ff, t + 1, t + 1 + horizon)
        ok &= np.isfinite(ret)
        if ok.sum() < _MIN_IC_NAMES:
            continue
        a = pd.Series(sig[ok]).rank().to_numpy()
        b = pd.Series(ret[ok]).rank().to_numpy()
        if a.std() > 0 and b.std() > 0:
            ics.append(float(np.corrcoef(a, b)[0, 1]))
            ic_dates.append(dates[t])

    ic = np.array(ics)
    mean_ic, nw_t = newey_west_t(ic, horizon)
    regimes: list[RankICRegime] = []
    if len(ic) >= n_regimes:
        b = len(ic) // n_regimes
        for k in range(n_regimes):
            s0 = k * b
            s1 = (k + 1) * b if k < n_regimes - 1 else len(ic)
            m, tt = newey_west_t(ic[s0:s1], horizon)
            regimes.append({"start": ic_dates[s0][:7], "end": ic_dates[s1 - 1][:7],
                            "ic_mean": m, "nw_t": tt})
    out: RankICResult = {
        "ic_mean": mean_ic, "ic_nw_t": nw_t, "n_days": len(ic),
        "frac_positive": float((ic > 0).mean()) if len(ic) else float("nan"),
        "regimes": regimes,
    }
    if return_series:
        out["ic"] = ic
        out["ic_dates"] = ic_dates
    return out
