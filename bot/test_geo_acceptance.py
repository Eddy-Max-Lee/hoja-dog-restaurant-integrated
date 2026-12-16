#!/usr/bin/env python3
import sys

sys.path.append('/code/hoja_dog_integrated/bot/src')

from myGeo import GeoManager


def main():
    gm = GeoManager()

    # Address number mismatch + weak address sim should be rejected
    ok = gm._candidate_acceptance(
        query_shop='日嚐 Daily Eater',
        query_addr='臺中市南區建國北路一段148號',
        name_sim=0.50,
        addr_sim=0.48,
        addr_num_score=0.0,
    )
    assert ok is False

    # Strong address match should pass
    ok2 = gm._candidate_acceptance(
        query_shop='桐花村',
        query_addr='苗栗縣三義鄉水美街114號1樓',
        name_sim=0.52,
        addr_sim=0.82,
        addr_num_score=1.0,
    )
    assert ok2 is True

    print('RESULT=PASS: geo acceptance guard')


if __name__ == '__main__':
    main()
