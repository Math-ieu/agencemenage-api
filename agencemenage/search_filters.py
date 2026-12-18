"""
Filtre de recherche DRF avec normalisation téléphonique canonique E.164 (CRM-A08 / C12).
Permet de retrouver un contact/client/demande quel que soit le format saisi (06..., 05..., +212..., espaces).
"""
from __future__ import annotations

import operator
from functools import reduce

from django.db.models import Q
from rest_framework import filters

from demandes.validators_v6 import build_phone_search_variants


class CanonicalPhoneSearchFilter(filters.SearchFilter):
    """
    Étend DRF SearchFilter : si un terme (ou la requête complète sans espaces) ressemble à un
    numéro de téléphone (ex. `06 64 33 14 63`, `+212664...`, `0522...`), ajoute automatiquement
    les variantes canoniques E.164 et locales marocaines sur les champs téléphone de `search_fields`.
    """

    def filter_queryset(self, request, queryset, view):
        search_fields = self.get_search_fields(view, request)
        search_terms = self.get_search_terms(request)

        if not search_fields or not search_terms:
            return queryset

        phone_fields = [
            f.lstrip("^=@$")
            for f in search_fields
            if "phone" in f.lower() or "whatsapp" in f.lower() or "telephone" in f.lower()
        ]

        # Cas fréquent : numéro saisi avec espaces ("06 64 33 14 63" -> split en plusieurs tokens)
        raw_param = request.query_params.get(self.search_param, "")
        full_phone_variants = build_phone_search_variants(raw_param) if phone_fields else []
        if full_phone_variants and len(search_terms) > 1:
            phone_q = reduce(
                operator.or_,
                [
                    Q(**{f"{field}__icontains": variant})
                    for field in phone_fields
                    for variant in full_phone_variants
                ],
            )
            base_qs = super().filter_queryset(request, queryset, view)
            return (base_qs | queryset.filter(phone_q)).distinct()

        orm_lookups = [
            self.construct_search(str(search_field), queryset)
            for search_field in search_fields
        ]

        conditions = []
        for term in search_terms:
            term_q = reduce(
                operator.or_,
                [Q(**{lookup: term}) for lookup in orm_lookups],
            )
            if phone_fields:
                for variant in build_phone_search_variants(term):
                    for field in phone_fields:
                        term_q |= Q(**{f"{field}__icontains": variant})
            conditions.append(term_q)

        queryset = queryset.filter(reduce(operator.and_, conditions))
        if self.must_call_distinct(queryset, search_fields):
            queryset = queryset.distinct()
        return queryset
