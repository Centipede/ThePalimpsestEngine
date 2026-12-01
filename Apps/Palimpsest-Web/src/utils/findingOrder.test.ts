import { describe, it, expect } from 'vitest';
import type { FacetQuery } from '../types/library';
import { facetOrderedEntries, byFindingName } from './findingOrder';

/** Only the fields the ordering reads; the rest of FacetQuery is irrelevant here. */
function facet(id: number, plural: string): FacetQuery {
  return { id, machine_name_plural: plural } as FacetQuery;
}

const FACETS = [
  facet(1, 'people'),
  facet(4, 'places'),
  facet(7, 'times'),
];

const lookup = (name: string) => FACETS.find(f => f.machine_name_plural === name);

describe('facetOrderedEntries', () => {
  it('orders the buckets by facet id, not by key insertion order', () => {
    // Deliberately the wrong way round: times (7), places (4), people (1).
    const bucket = { times: ['t'], places: ['p'], people: ['q'] };

    expect(facetOrderedEntries(bucket, lookup).map(([name]) => name))
      .toEqual(['people', 'places', 'times']);
  });

  it('keeps each bucket with its own key', () => {
    const bucket = { places: ['Rome'], people: ['Caesar'] };

    expect(facetOrderedEntries(bucket, lookup))
      .toEqual([['people', ['Caesar']], ['places', ['Rome']]]);
  });

  it('sorts a facet the lookup cannot resolve last', () => {
    const bucket = { mysteries: ['?'], places: ['p'], people: ['q'] };

    expect(facetOrderedEntries(bucket, lookup).map(([name]) => name))
      .toEqual(['people', 'places', 'mysteries']);
  });

  it('orders two unresolved facets by key rather than unpredictably', () => {
    // The NaN guard: `Infinity - Infinity` would make the comparator incoherent.
    const bucket = { zebras: ['z'], aardvarks: ['a'], people: ['q'] };

    expect(facetOrderedEntries(bucket, lookup).map(([name]) => name))
      .toEqual(['people', 'aardvarks', 'zebras']);
  });

  it('returns nothing for an absent or empty bucket', () => {
    expect(facetOrderedEntries(null, lookup)).toEqual([]);
    expect(facetOrderedEntries(undefined, lookup)).toEqual([]);
    expect(facetOrderedEntries({}, lookup)).toEqual([]);
  });

  it('leaves the bucket it was given untouched', () => {
    const people = ['Caesar'];
    const bucket = { places: ['Rome'], people };

    facetOrderedEntries(bucket, lookup);

    expect(Object.keys(bucket)).toEqual(['places', 'people']);
    expect(bucket.people).toBe(people);
  });
});

describe('byFindingName', () => {
  const names = (list: string[]) =>
    list.map(name => ({ name })).sort(byFindingName).map(f => f.name);

  it('ignores case', () => {
    expect(names(['brutus', 'Ada', 'caesar', 'Bertha']))
      .toEqual(['Ada', 'Bertha', 'brutus', 'caesar']);
  });

  it('compares embedded numbers numerically', () => {
    expect(names(['Chapter 10', 'Chapter 2'])).toEqual(['Chapter 2', 'Chapter 10']);
  });
});
