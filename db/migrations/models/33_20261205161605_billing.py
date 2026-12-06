from tortoise import BaseDBAsyncClient

RUN_IN_TRANSACTION = True


async def upgrade(db: BaseDBAsyncClient) -> str:
    return """
        CREATE TABLE IF NOT EXISTS "billing_state" (
    "owner_id" BIGINT NOT NULL PRIMARY KEY,
    "sub_charge_id" VARCHAR(128),
    "trial_at" BIGINT,
    "notice_for" BIGINT,
    "notice_stage" SMALLINT NOT NULL DEFAULT 0
);
COMMENT ON TABLE "billing_state" IS 'Состояние оплаты владельца: подписка, пробная неделя, этап предупреждения о конце.';
        CREATE TABLE IF NOT EXISTS "payments" (
    "id" SERIAL NOT NULL PRIMARY KEY,
    "charge_id" VARCHAR(128) NOT NULL UNIQUE,
    "owner_id" BIGINT NOT NULL,
    "plan" VARCHAR(16) NOT NULL,
    "period" VARCHAR(8) NOT NULL,
    "days" INT NOT NULL,
    "amount" INT NOT NULL,
    "kind" VARCHAR(16) NOT NULL,
    "status" VARCHAR(16) NOT NULL DEFAULT 'paid',
    "created_at" BIGINT NOT NULL
);
CREATE INDEX IF NOT EXISTS "idx_payments_owner_i_15c785" ON "payments" ("owner_id");
COMMENT ON TABLE "payments" IS 'Платёж Stars. `charge_id` уникален: повторный апдейт Telegram ничего не начисляет.';
        CREATE TABLE IF NOT EXISTS "promo_codes" (
    "code" VARCHAR(32) NOT NULL PRIMARY KEY,
    "plan" VARCHAR(16) NOT NULL,
    "days" INT NOT NULL,
    "uses_left" INT NOT NULL,
    "expires_at" BIGINT
);
        CREATE TABLE IF NOT EXISTS "promo_redemptions" (
    "id" SERIAL NOT NULL PRIMARY KEY,
    "code" VARCHAR(32) NOT NULL,
    "owner_id" BIGINT NOT NULL,
    "created_at" BIGINT NOT NULL,
    CONSTRAINT "uid_promo_redem_code_24c041" UNIQUE ("code", "owner_id")
);
        CREATE TABLE IF NOT EXISTS "referrals" (
    "referred_id" BIGINT NOT NULL PRIMARY KEY,
    "referrer_id" BIGINT NOT NULL,
    "created_at" BIGINT NOT NULL,
    "activated_at" BIGINT,
    "rewarded_at" BIGINT
);
CREATE INDEX IF NOT EXISTS "idx_referrals_referre_b5410a" ON "referrals" ("referrer_id");
COMMENT ON TABLE "referrals" IS 'Приглашение: одна строка на приглашённого (`referred_id` уникален).';"""


async def downgrade(db: BaseDBAsyncClient) -> str:
    return """
        DROP TABLE IF EXISTS "promo_redemptions";
        DROP TABLE IF EXISTS "payments";
        DROP TABLE IF EXISTS "billing_state";
        DROP TABLE IF EXISTS "promo_codes";
        DROP TABLE IF EXISTS "referrals";"""


MODELS_STATE = (
    "eJztfWt32za29l/h8id7vaorUZQtp6ezlpO4nZzJpSd2zlyaLpmiIJsTilRJKqnnrP73ly"
    "RAcoO4iJAoibTwoWkiYJPABgg8+/5/J4tghrzo/FXg+8iJ3cA/eWH834lvL1DyF05rzzix"
    "l8uyLf0htqde1t0p+mW/29MoDm0nTprmtheh5KcZipzQXZIX+SvPS38MnKSj6z+UP6189/"
    "cVmsTBA4ofUZg0/Ppb8rPrz9AfKMr/ufwymbvIm1FjLgcxcWfpMLIuk/hpmTW/erTDnzKi"
    "9M3TiRN4q4XPJVw+xY/JP3LKZIzprw/IR6EdoxmYVjpqwoT8JzyD5Ic4XKFi6LPyhxma2y"
    "svBmyoyZtknClfXT+Osokv7D8mHvIf4sfkn+Zo9CeeWDlt3C2dwv9ef3z11+uPp0mvs3Qu"
    "QbI8eOnekyYTt/2ZPcSObfyYjOMli4NvCQu43H3pPrzxYz5/IVWFtclcNmFt/kPJ23KfNc"
    "Tch/Q9312Z5nB4afaHF+ORdXk5GvfHSd9sUGzTpWQBXr75+c37O5r16Q8pv6v8dR7teEMm"
    "A1LN6fWczv6lcFLQVBsdE+QQ2CeDd3VOVLm5ilC4GUchpeZqzlU3miA/nSDvKAgCD9k+n6"
    "k0YYWh04RyVydBccNtxFLZR/3hw9t00Iso+t3DX3nlE3//6d3Lm4+ng4zBSSc3Fnz5yxDN"
    "3T9U9mhJ0QwwqMPJk/OTpvbmuMbOHAv35bi6K0P34TGOJv+OMCikmXiH/hDcTxWyjnzlEt"
    "bd3fzjjtqSOc9O313/I2Pn4om0vP3w/ue8O+Dxq7cfXlaY64Qonf7Ejlnevk5aYneBBCCW"
    "oqywd0ZIz/O/tBQKJHOYffC9J7LWMu6/eXdze3f97hdqCV5f392kLSbF/vzX04vKLi8eYv"
    "z9zd1fjfSfxr8+vL/JOBhE8UOYvbHsd/evk3RM9ioOJn7wbWLPAK7Pf80Z82cqqcy/ACCd"
    "/jC1nS/f7HA2YVoCMxD1ZZsW5qL6i+3bD9mypMxNh0mEuNdulN0F74LZKps3I+ZVevRkot"
    "6M9J0sss47kPd+ZQUy/K6T3+qKgjzwLETOdeEyWeaDinwYK5sD69IaDy+sAiIXv8iQcX4X"
    "iuW7tonQzwLGLYqvqi43S4pusvHCqsHFC0vIxLTpz7YcnzfOY5AsVcw7OIs26ZGJkl6ZZL"
    "6fwzLXAejTUp+W3TstN1J+abWXRO3VknP0OoHHCZ5eBglLw7fBA+88ZfpIz1Ub9p54pPu6"
    "4/Xk86pvDS7SP61h9mc//XM4y/7Ef58a2f9Q1mxmf5+DrvhP/Ps0+3MEHpH9aWW/WyOjSk"
    "Aeh5gXmOWDqD5m8gizP7Dwky7L51lX2d/HgKJPjTv7hzUoh0/G4cC+YwO0I/44ybRJ64uT"
    "ygbXHN2Wo599hiNj/hTwy6kJ4p6YL4T/I/B0C87JYBpm4BcHPwLOEjcMwDDA36lH4GHY4B"
    "HsAIYzg1n0y176W9+egmeN4GhnkLlOdSRWyaL+dEqt7Awyhl3mEeY6PRj4Lur9cPI2mB3e"
    "lQ78nX0h5KXZYz8Fapmp7WOAB+NXIfD0EaAWLuGU2YhDJTZxloziEtm8m7GJLOi4fATZwu"
    "Z51m6CRaY+GvyQsfEluaJ//HzyECIUJ8fR5xOj/AKoQeOHz8Hj8KPn+TTK4V/CL8M4rY6Q"
    "sOcSsGcIV2XM7E6bkPmQfUwveAiOwdIRRuOuU/Z02ezYABuCjAX3dAz+wCjuD+FO3+KkKD"
    "dR+Tb2gLzibMGzTEG+3l3gV8r8DIBiunGwjKSFogaFIu0isFvDtZaPdsnd7FBQkOTz/t0U"
    "4AcXNeT3QdVqUorvaVPFOIjmKuwj3TtiDNyD9iNCfsw1/sm+bkCkv+4uaD9uUZxi1WitCq"
    "ToqKAHiSBNPWUIKw/2GRDIAd99jnwGRfg+eOyoKgVYFwVZKYoADAll8RxkzwG47IPHisQj"
    "AGvhAHIJfSMdAsT4OR/O+RoRzdYt2YrlJdOsjilnIBj+ZloTa/59dWik67AOMdT3QOmE0h"
    "ABaRBKomAJKgtF3iRY4Fws7UHtFehLRkukOMh/jghONCBAgKMmi3+Zcwdd8ILsku/Bqk9h"
    "gwFGOIV8y4Xi9M8L0IkjYcJdeQEGQvRuNUVBoazXFpllT7LfXjC1WELMVTUbOjfyyPfo4q"
    "hqsz2Ij2PBoxj9wQGTYi89hrAj0Hzffnr2N/tpw/1bJdV7l8Na1X1LEek9K96zUWyH8WTh"
    "+qsY++7V1HDyiTe69g4guDei82S+/tmmfKyQHisXU3/Z1ON304OUR69P09aoPP6Gnr4F4e"
    "wjWmYO3Yymg2rvyRQcX3DPZLGXnlvT5RiI4AcysmYSkWVVhcNhaTcsBT8owyJmtH0gh7FS"
    "7ZwzF9wO3QCghAV9K7B4mls5ocnuEnoUZIMeUUZBidJDc3wnHKccFkZATGYszvn0z6Ang7"
    "VGkcJOwSrZUDhNlG/lmH9ZTRM787lIXKdNteSj126s2mLbRf0HsCmSjcywV2JWLEm6aVnc"
    "iXEsvf7VRUOaqivs3Idw2BKc+G6VgVcGH2a/S3HhIpegdEzFc7mMdEyFjqno2P2enDvuV0"
    "58n1x5URBpjQXNzpUfu57aVi1IuqVJ2/M+TW5qf+K5C5cDn4SspYm6xd/GNJUZE5xg5Stz"
    "riDa3xHabxnfZqtkhi4vWYjsk2ZIu7X1jsex7SYMg/DmK/L5AdJlqxTJo7TfBKUdVdS7Cj"
    "Fn41IDNYQaK/uFKCZqY2ctJsiNCiuB3lPkSTDUhRoI9Mli/V5YRxmhKxfrikReXceLiBeU"
    "RXSffB2wXpYDLwuMJ2T9uih+CTXTZEDOuZF8d6vp+fLprMfEHlkzhm2Uqh4GNkG1PX5T6a"
    "vYr4ShgW0B9fl4T/E08nitBnB+IzCcOdT9U4FJNnjurOS3NTU+3b3a1rFMVebqniLgwL5k"
    "82SIKFyGLg+aiZUFFbIu5nu1+jX0BFZfqCZImypagmCxDHykxkmKqKMqlzrZakxxthrTqn"
    "LyuKKIxnV24li8E8fMTlx6tqOUMKkg6CYHBxd1WJj0kkRiMUyMEjQduvETy8fbhe15kmii"
    "kq5LUuvQvLwo7p70H7Lb5vbd9du3nOBKRRn/AOL9oD3i/dwNI/VoNUilFcsyhZ1nb8BeQL"
    "Qr7nYYSVY373TlekpXdYVsjwmBTxq7bcw6l40pvmvM6lWT7TllVtJUmpPZtO3FkpcrUuze"
    "UFJ0g4P79nr3g9hNXsZPqSw7SCuEWv8sOUwLXqkCKJawS5CzOVd458sGOxRS6e0p2Z6pn9"
    "BssoFhuUKomdxOG9RtHIRPaeKENGn7CccMRXfoySxRUdp1YsO+9WxR0MSBFfdQ+c2GT1M6"
    "Zxg2DvMfwoho9nFIlJxQmLfriuj2h8B2QQ1nAEjgq2CawKszNucZa9sgaf/WGGKgF/8FY5"
    "AAiR+HV3xbk2b7jtkutyVRefGGQivLFRgzYTruRNmPBJEZdE4CTAfyCRCGDXmJBr7PPucX"
    "8MGA4dAYRWUrFGXF46T2g9nqcvsZ6MSEoSTv909JwNqPd8ndcAaeTCfSYBJbUDuVMzrFLC"
    "G5kc4CBFeg6xQGjwyy38yBUQz+p/QwPCOGN5iPMP+S/EzCS4/RSVp3BGQxZDNSWFRmCWgL"
    "pKbOvIbks8hZW34TvBSPMOqIsuf24Gupz1uUn5FNUovgSwjdCPQimUt7JIjnsrqH6PyOlD"
    "UUzwXk4aDSkziKuUMIMSf/JrTY98t9Qu/rNSlF2FSNnBOJiiLa1sjaNpfhZ1j3cbMAXV2D"
    "TOTjSh+MykozirIj2Q7oXTusozkbijVnQ7NFFULSCiA/eTY/n1vZKBU7Mm/7edGvnsgBb0"
    "Z5LC0VfymMxEWgrw3OcZhCXZgvnHGjsoYZ7qpk9oYoAKYJhjc7HA1Ixp5dNDjJNwP0qhf0"
    "Rknhy2uKfThm9mAsyPWml+IAS4GhVI49jTwklaA5jl8ZzWk4T0tx5ZAhTKEuiCO32CRzcP"
    "lznF/HYXCjIQ/H9eKudaibjrvurEJSR73tz+QzwXlnSfYWBbmgSqoj4FjWuhvw1NXM5DIz"
    "RAuuQ+Y6hpZ0mqmtEbZ+sr8GYTIwUUlGql0qcs1JT4XSjBnWNyl43WNQO6sYzlXptbW0BP"
    "ldsDgV1j+iKsVAfI9/uizhvciyQAaWg/lTBvI7DB1RFhvnCfvO+MKQZlDJoEREAUIKm6Wa"
    "aHUvmcfk0mAdqcY2KFUmJZrALMu28cVPHoc3/AuO8EHZehqWPhj1f1Fh7RROG7Am3xTTVe"
    "T6KIom1CzPoJVpTSBVHfmMG1VEFq8pE4QFa6FB6wcbl+UY936QbKH73KxwnqY6tD1PS3Fa"
    "ijsiOUNLcU1ztyVA7m/pVSRCcWWjFMKB60wBv21Yr64OkOEF/6rCmaqXyAlACNDbJb9kTg"
    "xRXsutcAYf2mne1eEdXRKTC9Ig/GoYao0ah1q8+UAfqSngOmQN2RYMxCagaArWWFSCch20"
    "G8NQeXlNzWm5mMWLpkHMyhCM2cKqrPoJs12kKWQLm8kJLLjCeovRJY4ZQxA1Jbs6xrywbB"
    "m37wSL5PSdRd9Hjr04Xz5p5KiR4zPHNho5HgFyfIXPtWvPtfkuF7Bdih/JCTmx065KieWl"
    "WgCRFynHERN6DIzJJQxOeaiugn6zdXRQ1vSFcX+Ob6pUi2AOrkxjGQZz10PQa7Me4KlCHY"
    "EfhOZLrUs223D6itVXbPcuASpuLT9i67ovFgTdTNTRjNtiJelOegOpuS0XJN3k4kWdhDsX"
    "4oQ7F1aLnD//Z+U6X+7QYunZ/DTmdAcpHPk97TqJSV8VlRa4CanQFgQvKSB0C9PBUdoXub"
    "NeP71GYxi9QnKt3Qvc6+oI5lQ6u7UFS6DAW7sAyXAkMFtqJiozcS3QyT4GjXM0zuk0zsn+"
    "r3BF5/27eT83j3JUa7boai2trdZy7b4O7TnXaJc3STGO7U5maS91hytoJGEsGLmhqdadS0"
    "UR9AAJlc0XhMUSg8sVaL2CgY746WP+VVmEnwJIUSM6l5Q1F3lXHSc3Gs7Fq7GFxhaHxhba"
    "TLFL7kbBKnTQZIGiKLnPlPnMJdccl3FcY71mE9gh35l8RSHLUnkaX0DWrbRVjeTxDVE6M+"
    "WMajSd/s6lJ2tsxysl5X9JscdUlUvkz1LmbcHeSq7uOjk/LySZulukvL52b1EcJ5Pn2tFB"
    "6zqRLoIdGy3GWRfetwWmHkfdjS4lhGltRF2v8smpnKV5/z2epLNcudNM1Ygax+hYXDOiqm"
    "F001etModVzp0kRp9Vuo5k09k3CH10cV5MIghxWCw8YnmkeyyX0KIsvzPb9Z6UK3BWqPbH"
    "uuGBWdcSjPQxiwJHoQwpMX2keCkkvdVQE5vulA17hck4mQSoWPNKQmCtDQM5DOYNrH8+cd"
    "GjA1ZJnAEnelWunqbyYn4mYbhOEKLvczZGaWk6gTuiZpeEXRpta7R9nGj7MViFShgm77+/"
    "29dqD275feWieBLFdhhPkjNkFSvhPwF1t5SSDfMS+bONOVmhPVI+5slbokngKyegYon1Ad"
    "kavJ1GfV+HzqP7FX1cZcPm5lSFXaRoOzOV2rj3JEy6K4f5UMlhWJiFQGAKieMcgU7Qy4KX"
    "KZOtcM06kXJqVPc3dKMgIcAiF8+RcJwDMCcYUE1w8HegE2LHicN0sefIkPVg4dCJIL1ekg"
    "MuSZ7OyKxTft2Cj2PlK8o9WZ5PnhoGCISn0uQKA+GpQh14DR3mpWx0f+7ZdHpPVFjn2elx"
    "To7y7Cy5P3tBYuNhXXOwFiTGfSTYM7mEt91KMnwRJQigX4cbLoH/t3BBc78wkNJoNIDcZb"
    "3SmboDecF5SsCtO3JxmQAdva7dwvYBXbVb2DPi7nFVaG/GZ4F2StIaqWbtv2jm2pPN2MrQ"
    "auZyypOqZ6nOiXTxGu1ct+f7abWcbcRjmk7zuKUZbN5hX4i/YrnyhKPiqvToyTRcuXf6I+"
    "jcqA/er2ypNIA0gXN8VeriEMLePUP+ZHBiCPqCDlrC6zUr4bWtrt6+UXODlfW0WLenQt8b"
    "hvno+J76PHajSabFUYTTkGyPgHpnbpYNAuq9Rkw9f19VLA5nXFG4tGiqjrB212oezJQUIf"
    "DOU98On2TMzOmqn/sTcV1oHTtln3u6z+BOTbj28s3764//5G/VvH9aqvUhzB508vKfdzfX"
    "XA4vXLX8IjRVJzfrTtAV5gs/W4v4PKWpOsLNw5yq6kF/VbqOsHfXJ+teDRCHZp9ZJ+GfKU"
    "74Z1qs/SF2Y5fnPffftx/ei6wPJU2FjZ/8ZH6/zlwn7hmeG8W/tZKpEiams5Z/8tWvu3I3"
    "pQ+ofvLRY/Bt4tjZOCf2NPjKOVWlmJ//AG2dqDgj29EkWgaupyxTVSg1Yys+ogljFFVXgK"
    "SbJ+0uUFXGFKIW3oCdFGUnudpMwlqGpZH7H96JKtFTUWTd8vzes5ZqaT95gc3ZrGJ8AEg0"
    "PKgBD+ZBmFrCVFgMSDSLa7A4tL9N/h0lY1TgMaTRTK7B5GmgbpEpafQpLLXHpML/Qxislo"
    "rIgaXUyAEbC0LbxwNTMhlQVB1h5b5VXDrTmoTjOtPaETsqvQ0eTsROSmlrr46Dkkc67jJB"
    "mNyjKBlB4afEdRYiHZT2cknTJb+hA+c00N5F2ruoE1tYexftNezpcHjiOQtlLYETJGhfAC"
    "dAqxRO5MH8B4IT6CvC+0mDCQ0mNJjQYEKDiZbyuDip6x4HBUE3j4HmC3cF6WMU3ZMhjdY0"
    "cjWNPvqmzFZIo9mqPb/34fmt/ZK1X3Invnntl6wjPjoV8aHu+0XTaQ1XW7L7HPoMaN65vl"
    "sRnp1wRU6+3Xiiui0pIr03C4E08u1l9BhwpCexV1yVTnvG9dZ7xqUi5ybMrtJpZtdhdhC7"
    "W1Qq5ZJrlCDTDmp3LzELtbvXEdtnfwnRHI+ab6HF7b06Ntpl0bVewnUbZBC2a+fTJnmSL0"
    "Da6SGTSJhkgKbShVuwGScshmmiQX0d0hWWD5oySYqpCvfrso+fprdAD2RfHjrnRlaqh2Ke"
    "pLqRZpaQWVvUNmqbMXnnJvxd6T/F9nq+fkkMKAV6pU2A5EbXyMl/zVd+trLGdOV6setH5+"
    "lr/3LSbnzZkmvllzBIIxdfJg9bLXn3Ct1BerEscdfJNOt7wILD+pjY+TExdQMVewnp3hFN"
    "yb4NJctEGA820OzTdFqzL9bsz90wigVWPlmMPKTqyObdg83UszdgJkWkeVlkcrG/biC0Qy"
    "otsrdUZH/nhmEQvgxiHq4qG6WYapF1m0yD+IB4qi0FZY7DYzoOviB/gnwnfFqmvFGCBBzi"
    "DXHBAU6IAwADnWFgZ0r8lE2rCIWqQKFKp7GCVvHvNYd2cr+6ygn1KDpdlqYtGOyVFzhfbh"
    "bBv10eCAOtUhTmpP0mKO2oYDExQVVIqjakyWjrB0wrKJPZt6dMJ1BS1XKM/2cAdf64VORj"
    "9T9VkZI8BTaQapLGd38xnFUUBws80+SOS18+nfJNHM9qdtzKKlH85GWfc+wu0OQLetKlK3"
    "dd2KRgeV2wUBDsLywoOQ3sKHKdLQwMu44NKjasAichTTdjrJp3uV4md9AkG77C50wTdQxt"
    "bfllA6xKn7VKVhiW9LhlgDZhqV+SRwmhVNZYA0mln4iK6wms+k4AAL7uZwAZwE7YXWKMi3"
    "PPKV+MO+Shh9BenGdPGNCNZX9SaRvADcppA/pMXACfCZMp2U2BGU6BegijTOM0u9BEXiXH"
    "yQc5OAPHrYZnGp51AZ5pWLExrMi4oKpRpIi6iW13ok9cLdOs2miWsGrFy8Yg3Iss4f72Y7"
    "89m9EJFksP8W00Ml0hRafjsVoDcDNN4G0Wd3yL4hjzgkG6nF5SyIvlGBzOPIkwhTbmHokx"
    "N0HYvvoBAaj08VANDUqnqMpQQKUZWrnEMolcGdlXyI4e37fkCvsUofBt4NjZIJmrC7RKr6"
    "zU/D7xyo76onr2F1W52rUdOguKPX784aqx735c47MfC7/6MesU6z+s0vhe5zGIEKcujPSC"
    "4lDri4o1av0n8NEkmM8TGD1ZuP4q5tWZFJ4NkifsT34djFskweYcUTUU5jSdtMs0U/mlJR"
    "f+/waug27mc+Rw3Yxhs/TK/5p2nKCs5w6kU0ntB62137HWvm3hcM9Cd6pTMDePToGUX5xY"
    "dfdqSdHNTfqsLqVb5xHNVh6a3dkR11uA7iC9mKK86yRO+ip7DVgw7QICdmqY72AGWkcGMG"
    "/jTldrvBhPz1NMFBrfG+fTYDE9ewHs58QRss+3k+dJFKDLpFEloN4MszGQRBBjmHsBEbeA"
    "jyjZuKHMj0BzZhvthAYjm4GRvSaAPPip3rxLogZzGsx1DMwdsJ7GscTaqVYs0NUKdLlZsF"
    "ubyD8YrnzlwMSSZlcnaGdtNS2R5H5OVvc2OYcxnxg5DjZLpbiHpOMkwj039fwm3sdQhKAw"
    "P3A/ngtCxnJXaPzTEFBPSVI91jGZxLNRogti3JuJWEKizaC8lA/7FNKDadnQLxq8nUnINx"
    "z1OKPrGfwZDft1vMg1T1V5+tn/7N9jb677XMq8L6HKPUjOaE3B64DACodBM4kMHJXDz8VW"
    "0Dqmp20wc3LA8C0sopOISI5YDMM18fTngG0mK0HjPwflw3lcTbiU0cFZQV3CHPzeh/vqjP"
    "AeVTcD6UaCQpkHjpiBUsSonBk90ITM7A+sfBGylUX3bFJLkvpyBMZKQk6HBjOXC7AV8fCu"
    "BDuKLD+1FmSsvZyH+JXnydhQ+NV10PnP1+9uJq9vfrr+9Pbu9l4SJCGrt52eyNr2om0vWl"
    "zX4jrF3QfF6Iq8fzc3aPMaOvWCV1uWutrMk6rMVtJSPmq10c4/9QzssNwVZ3suCHS6506m"
    "e772UMj1E8INUhHeTruoyO79EhdTIcCmALxTAccgWT1JYs+2QpjNkUFqp93H4oR1gV9GAq"
    "JFUvIaAbVfEVBzf+Se4SQsPXvBF8k1qziswvIPJd2bjEhHSVEw4w8UFIlULSqJMC1ZQfQA"
    "jAm6EIfvs5DHeyKl9o37tLpP8vWl2dXuGQO5BeVBGBlP6VrwiC7x36GWhVk70qwqjxPBl4"
    "jYYnkROs+na6Dlw13Lh20JcnhGmnPaWj5Ti2oi/bspyzTjQ3awcp0H51/DESEzFNuux5EE"
    "JdVUShKNsDcv2Kftt+r2W9UcEAdI/TA49D2uU/Hu8/LOKkaoMhgQae7KuAvkFjUOVwg1l2"
    "VcnrnRwo0i5YQFFJ2OBG2XAu3dKhsZX4mWNfbWKtImizz0tJY2jWRJHkDBHypkKD3OjNEU"
    "0XoXoG6YMooOs3hqfzp9wXolWOxjoZsDY3onA0TQrG+CpzJOGiM8xxlUpuBO843UVMM+1w"
    "9Gc3RbjmoV0h6hZxdVSM/jCtc6pBNlHVJLbuu3rv8lcmz/le08cm9suoP01vZI14lT9FUP"
    "Q6RqI4DzmzKe4F+wUQCx5h5gCSGH9VX1yM69FWkDC/M6mEIYnvt0iB30XCOWElifGvciP1"
    "nMqMilQixFnAsqd8CLHm1zdLFmLLhV4taq+dwgnz/7pwLEIB4A5zXizsTZk3LwtIE/bm7Q"
    "M6hRpX86gEHrpgEZeykPQJ2XXQm1DV8EYaBF7YCymbjPwsonczFcWobBV3eGdY658lxXGt"
    "kDaoKMr3uzQ5pu3u7Ne2kdl4WoDjgSYyPWvKZWoqXT1VmaN0566CvyFE6/on/H5J3GjBYh"
    "siMSflXXIAlI2mSQTF/YKYPkH0s3aVbWtdN02tWjnUGShRT5aHOdK6n2mkJm0lWl1CAvfA"
    "3GoA34YDWPQcPQXKgfFIlFEALTsWkQQjOKTeKVRxzewJMo0MwpQmNETrBExo/G55MIechJ"
    "Nv3nE0GYo2bJev2szsCnVbTPQkWrA8Ke9816m5fNkNyut7C0xvobVqkSB9YwgvJnQtf2K1"
    "ZrpHJVgGcPwD0EQ8HtTW12WDUIr8A6YfJQM0q70MNyc1NADS9TfOmhF6qcIEo7k6/q1Qux"
    "94WggtEBNMl5C7Xv8On9Ko8sqHs196vA5aQEgDyAKQ9hJgVq1nBC8D1EL71tXsG2QIXjqH"
    "qgq8mcbO+aRUWUptKIik6zINhn6LPnbaE72mnMAPojRqFvc9Sa8h0JyPa4JYszoWU7siXo"
    "9UN6Kv8NPfFQa9EmRav4XP+CnlRgKt/4W+ASga7D2iwIdNiHCXuwUmUEVSuzEqhYEPJcwU"
    "BHBsrll+13UniEyJ2LAVWdIFqS4YjK+gOrGo/LWQh9Astn8HATgQMk7vIHPoDVS9SiJYLQ"
    "lpNLmpS4rvEsymGjnmdAT+hSaoA3Uc6fuAEifBb0jntML8IZ3AtCbdbPhdWDjiAEVwoj/o"
    "rCLDug1jFqHWMHRYeSv/lGZtgrjykEZB3jbxNBhd/CBNug2WSGvvD2pW+HT3y2VQirmPaJ"
    "xE60j3myfUaMxQWoTcSAl2/eX3/8Jz9X8UuOcfnlP+9urquJkuwoQf+TDTcoS32E+1SHcz"
    "5rM0Ja93QaxJJExpUeUqFshftukM7YHDCgjoKiRgmfh0ABTIAazG1qQpCoLA8Qi7QwEfBs"
    "q6eLDPJHMnmcIBjvjXsoxaxNh3SHPJSeIMb9bcY5shvvKS9pJBcMBpkwgJ3hBzjCLZuQif"
    "9OOTSwkWUkfRSJUYPKeRuOFPSdQWqSskkkAOUZkMBr5wqJm6QCDJRJiYDJKPuHjnH6NT1B"
    "e8Y9yfVwT+cbBmF0UPqjpGLHUHgfmDwVPTgGMxI6ekBLBAwYHII17J9jng9gTAPIHmX12e"
    "FOQTNMUsz5DOS+7rlAqI0ebbt4ZZJiVF5yNLPF9UIAiS4ZokuGNIS6dabcRmuCKdsxKTpt"
    "yayUVHqYpEBf+Vai6br1Ue+7ahVmla+YcLxC1pELadfRMOnrkK+eMImm0yoMqZ+pVhPtJ+"
    "sXCsNAKTSTpjriI6ElGrfMveEXz+Yq28rG3nrnh2XST0XFxhhwc43Bdt6asIiTWUedMxbG"
    "8w9YCtAXPpYk7rEpW3iN+st0BIkxDxHCWq+ymFBeSyhl7ySYi3R2mpubc1MrRFp1xUhyAZ"
    "CjqHYeANK/m4HYzcufB4xuPRZRKQpWoaPmWFtQ7FFVkp6NLVOUtAQQpXDnp0QKWIWIB4lg"
    "sxQUZTfMHPdUcQqtY/Fhnd+gtSU3DNggqQ80AhErCKh1kYe+UlUv8SULHdMG1IVsQ6dDYK"
    "Qjr4IxJMS8Ak0jwFeRjMo6ewGxSp1IGzJRCDPomplMlU6euQpaSy75bqB6UQ66KKTAzCV8"
    "PhtYNIaT3ga/lobgGsuU2wDXbBGWQXBZL6HfL1XHFtDBujdsaaArPGMoCJBXwKo5pB4QG1"
    "zGRkuxIV90SeHvwMTgMGmRgmQmu2Se1Yc72Rj2z34wwC/AAD2EgWamce+5CzeOzpMjd+Wh"
    "6F6SsitHi+S41p6tu07VpeH5VvB8XuKKuiwEJN3k4tCswcWhKeRi2lQ18HYnVLCtcVmQn7"
    "+vgthWOBCL/t2SExtL3rVEoRsopdorKfYoAc7sp8YEwAZiK1si/X1KK9K+SivmZCiC434K"
    "2qXy3yqrbevgrsqupzAfPAGSsOChDfE0rCsIvOByXEgFGEGcaQPQRilKYYQZJzFD0vnT3a"
    "szgjehvycbtQ9xbw6XTyHyAxOcUrFQnAwHAM32z+o7v/HCufjlPTXv98J7Is7hMY2gVLYO"
    "/Gf/gD6eolIOmANX7FpQWTkGgA6BvpTnqFSUyrNJQDFXmPMCCD757iIzKqQa5xE5X06dVR"
    "giP/4xFUXNizOJjAMtCQuUbGYnu0ayC2USxXYYa7FHB/R1W6Ve7uu6gAp8CVooAqCUnAhK"
    "+7RKqXObymJPbW/Fkd/FQad5//2dAP3DHqQtwfkvg/g6ihA3C2zRJsX3aWCZnXZTzvhhYW"
    "Q0Nu7nroeSK+AeKu0hVBgD4GhB/TOrHCbJAdgn4ZehF9W3UclJAa6aQ8iKn0CZFpj4LmvI"
    "5kawQLQRtC3kmmdhWg25mYECg3xLjeZwcxz+7N+nuzyd0Cl89hohQYStrxKx5Z6EL1Pxdm"
    "xOOvJwRk6hHIcoEYwt9gJNadAeBuvIiCuevGDycrBrzvNy4jyQTJU2YpVDsWCUHiMA0YFm"
    "bLpAmBQEieUEvI5pM6lNoNN97Ek6KDlfH3OVNFoykMGtYyrL0bxMIMxDIeagOPlER7io6+"
    "psyb9+Hf71xfzrM0ZPjJmUjJ4lSTe5aI5GNdiY9BLyMWtrkzSV5uUQCFNZ01pZKo0UUzGT"
    "QMUqm2MBOiFZDEIcXlGAms0OjB8C8xiMhNhc5PBO5YqzpKh7LH/piMKtp2Ag0HuoATiskK"
    "2ZAHFROIJenXasTprjJFsQIHTmqcw5OS+gvxtr8YCCCn6z80IQwjGEDKTSY8hdz/AAcpHJ"
    "uM8idL3AsT1EsqtU+F1dJ7HZaAwl9zEc2HfMkOB+QWCBWOFvtG0EyUaxy9sGLh9p/MjcDa"
    "M0HRTigN7XCbdid4FEkANSVng+I6Tn+V9aikFCZM8++N4TWV5Z5o03725u767f/UL5EL2+"
    "vrtJWzLVW5F6I//1tIqai4cYf39z91cj/afxrw/vbzIOglR5Rb+7f52kY7JXcTDxg28Tew"
    "Z2Yv5rzhg2FnWTdaUIu7msHVnGfNrSddx79MzziCWu5GoJ44kdPihxERJpRmKhxPZ9ZTfS"
    "kkinaaHZuUkCkT1kD2ka5+xYZ6fKQZ17hZt7ZcMUvBzybjk5N5KCV5K/Rg62pBlsNkFb7c"
    "pW1zWwFaKl9zT5MlW84iCZvuRao4O9ni1c/3o1c7k+LaC1J9PE2mm/iV10rOfWclEqhmCl"
    "EsohIC8LB5Qw0H1iDtRuwG3XgoopefYPOg5yQFWhA+oeuiZK9qfg4bwEq+tiJsHQ5pTaiX"
    "KWpvLClqomuuIefBRfy6r5vhe+b6HcU9Xrdc9v4sAaveRsCtTVp5BK+7NKHCzSjKpqHgIl"
    "RTdNs1YdA7clNnBbjIE7tsPk4FBPTwrJdiRlPIs9OkOx7Xqc7MT/ffvhPZ+3gKTC2U9+Mu"
    "dfZ64T9wzPjeLfdrVnT/5rvvKzb8WYrlwvdv3oPH3tX052gnFTXlAYl0mlXc2aXRE40gdU"
    "U2nLsmyukQRleTZ3pHdverM/L2tKm6SYOxTFt7GdCVl8SabsUUOaiVFq4yl6q7uXUMZ5GB"
    "rIeDZAQ7mwXh+VNkaYXgV0ZTPWMC7R+e9GzXQrl2ewwDjllsC6OVOVKdbkN6LyP4IJUdRs"
    "+hzot1AnlDURN9Y7nuh1a+O6kTIoorI+a4vvMBRNrwWVSEmepooq4GIyg4G7h6rS+QM1Cx"
    "nzqBhmSigXPpwjPbMB31CSHoJXsEHUjQrEbYmVPQ7peK8JmQ5tLWq4wHuWv3Hlxy6vxLss"
    "Xpai65Z5aN+5Ut2FitRGumuJbXOJLWHhJnuaItNbup21MzPBSOSGXzbWEJgUXfEH0OgAPX"
    "4hdh3J0UqjEM6anhsfgyDGj4ZSAEgvn6cDrQXzTOP++vW7N+8nn25vPk7evL69p1DzJRg9"
    "lC04ZQVVSi4KrD6a3Ttkt/bkbs25KkO2YeAp+UHl/btplGg+6s6ezdBsMuWEz0rtZoBKRy"
    "ZvWoCqfapxHWnQCd34cvmTZz9w4R1pkoO75XIyT3qpQDuQNh7mOqS8JxwRyhDFq0mTj3AK"
    "II9fSJ8HC0APTVKDW64HrpWtvd8DKT3W5eoXYDXNPxX+bQG+DpkKYueQayde0WJwJchiJt"
    "bMiNKYad2Mgm5mtZxlF78qKKPptHZGgspyVqmjMppSo7KDorJs8C0BZS/5lTNfrquZOVUq"
    "ljmAqGG2adA9SwD9c6fEgRdkdKN6QVwxYxPSFfbZe8+d40+FyoM3hC+H6hxxYUjKhAmyPp"
    "MsDATiCJCX5picY9qr+dD3khiAtUOT+Ez9RZNbMFLzaS4pOmkYH/XrqA+TXkKRIWurQCl1"
    "K6K2INbZnqrwX2tjtTb2SHA/J+9LDpxU15Ui1JHIB45EJquhevRRZPpSaadbSup08tp2s9"
    "OHU04rb+zJa2kl0HZW9KsnMsulMpA9m1JgO5SYBpXdIF62yHsH6Dn5uPvG6+tP3/89+e/d"
    "9SciKzbn9kx5ekyZl49YaqoALqfOlECS1ozciJHcPOxASEsL8G2VfV2L3Ecgcnf3/qFiNG"
    "3O1Z4iNEF8ps270ilc1kqFhoRPKc5q16X8U4jQf5DoViat66/ledZRRZfN1tRAzGF9CQ9d"
    "WIKeMkyzIU/w7hiBq2XDourkEbBivcM8wtphfllrDnXMxFI/gpcwmx4D3ozA0XIICxZSmX"
    "EFeZbzixzcdfMeHyLoJe3wkpLCNMpRZfJ0KtzoMZAipkEzzA/QqVmOU/vaDKMxYdcxYYeZ"
    "rc0wHTfDHI3IkiosOYyVZUbMSXRWRG3S0iYtbdLSJi1t0tImrQYPwBZpz97aU+SdCJRnuL"
    "G3Vnfmpf3qqc7Eq7HOzpC9RFsatFR5DFKll395dYXKgqCjkcGN1zPVYF2DdQ3WT8RgvUUg"
    "5H3Az5FZtK2HIH7SbTvjHUx+R3lJNJ0iEf/E6u9hFO0l+N1kngddPEYk5SK0FHC8SWrlK2"
    "l4pvg5gtKqegX2vAI6I0yL7lQxrPbJeUcz+g79IWBz3r8ruE92a9784466MJlw5OLSfPvh"
    "/c9592qMcmvCkY8GF+p45GeBC9sUj5xCv7/bITcouWhbDwuTgfjJ2u1AN6X1UC25MNsBTp"
    "6pHkp7NzTh3aB1UVoXpTEHF3O0Shd1i5xV6MZPr4LF0kt5zUMfbCcpDIlI92QDkv4qairo"
    "GMvJvrZDpQHxccWuqdhD9gIqNXog5ojSbeA3TTkepDCB2gBMSVq0hA7DkvIjf+m41tD65Z"
    "uoTso+4Hz1ll659q8c9hi3wIyIl/QlM1hY3MSpr9AbZOpFHORnZtSDrOtgVIsrxMubV0jU"
    "BNNk6wAhiiL9czTQftqtgDBakjlMkQ4nCDmK1Z+8wBZVi8gpKnydpyTthIWywL0Pn16+vT"
    "F++Xjz6s3tG5L3scB9WWP6U+n/+vHm+m2Vh7EdrzgVKsXSYEmxP/30SbBEmQDa0pzl6Csi"
    "IJDmojgvaUnRpsSk6Qu7lJhUS4zPSGKklVRR4H3dwMZTIdR+qlJNIOGV+udTIdU+3Qfw6W"
    "6ZhuUmvdFOJNoV3KFXS7NSXo81i+IOgKgN87kTOYx1DIERy5dApoSlRYFLCEyFT6iu6sf2"
    "skVIx6SU57qUMD9C0ZA4ooAQX/GMoZR5Cf8Bp09UE/CBTOSwNTBAAxamYYEjoqjgqkz0sh"
    "x6WT77p/ekpvy5E6z8LIDc7A+o0cKMAyK1B6WQujz7ATJgBAZEqaeoaHx2qag0BMLsRzBV"
    "wBSMiNo3jOqIVmEZkGWAjtX40OkXaipYqKgGAC1/05oXrXl5jtDxSzIhFaVB3r8rLm20ws"
    "CsU9fEFNc1Ma2qwuAbch8eOahborsqSbTyKs/dhS82Fb0LIGmT4qVrFWG6pXhp+oJ7XnqX"
    "lsiRL13PS7h+G9v8yBGqXSpFTnHPSVR0VZEhWaEA/zIH+JTK14UAqISWRZJdCQJl0AyLxE"
    "LQTWqP9V+IZCM2fxYRSmD+KAr9wtyleGhzxpbIGc6cWJVngBX4sXP2TeAhsNIap1gbfBGV"
    "e4yK4YAofAb4MuKHnui168zabWGuDr75G4B6SKXDVupLUNEq4WKC6B8Ql+USC2GVsJNuow"
    "NzXMdMaI7FdsK0jcZNyQBsj4uaZDsYUmmLhkQs9YPYddBkHoRqDKbpNIvXszjBVg8c34vb"
    "he1569hc0O5Px9Lfms1D8/KiYGz6Dxkrb99dv33bqsQwv9hPC4F9Jm+SYuol7qTi6CpAVS"
    "MMaS6MBMmH0blxX1wV91BbTOVaBfhlCiEIB2iJFMEwYyxlIpgzyOYKP8K4Qx56CO2FUR0Q"
    "lcF3CKEP5c8HUZtAlW3BwsemIKxaM3IjRjbsF/mMVPPmwLq0xsMLqzjQil9kp9p6yLgRXN"
    "weKu6fj7tHim2RdZ6p7+jSs5Vi4PL+3TRgNJ+LaYlCN1D6zEuKbvKwzjcu/sKZ73tmP3EM"
    "F8IPO+/eMbPkljcNyHm8SJ0XFBhWEhwry47LRtv8EdcR1/ilTYp2tZOLMkuhDMlI7YRt/4"
    "aPJ+HsL2GwCF4lfz/haRaKxp5Ut5B2S5Z+VjPdm3g1thD5HDLM2lIL6d9FgWVo1vjKh6bw"
    "K0+b5IKghtfbnZoaHSpBnVWEomQ55ioAkaI5VsahP5ZumPBB9Xam6bTBpMWX80c0Q4ucV/"
    "wrGnSpcVGHRe+d5IfPL9ZClbVVfnitta2htT0o9Nn3Zd0U+OmCqra7J6gWIY/mlvqI5igM"
    "bW7JkqJNei+FpJeydZoqkDpkzKywJiblPAhLwzdS6J1Tr1UwnBH0CITBVLn59PQesyPZ+J"
    "tYgkW5vTW/ZPzaQvEA3q52vFUItWtjfddGwjr1S7tCqE2s+to+bClQJ3a/bsTlKqWW4aWZ"
    "MlKYswGXK4Saye2EoNcodJ1HHgAlLVL4aZd9WpOPXOs91qOAryiMXLVU2ICkm9oPczSqE8"
    "s8GomDmdO2yi2UfBoKTCTdu8nAQa1s4gNJNvEBm008eWOMeO4t4kBmQHKoQObt2LqPkOWD"
    "Xi9//n9IEK9m"
)
