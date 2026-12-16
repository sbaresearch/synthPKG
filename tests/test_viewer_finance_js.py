"""Finance helpers (viewer/static/finance.js) under Node: category stacking, merchant sort, salary strip."""
from tests.jsharness import run_js

def test_stack_categories_order_and_other():
    got = run_js("""
const two = F.stackCategories([{category: 'grocery', values: [0, 0, 30]}, {category: 'sports', values: [50, 0, 30]}]);
const many = F.stackCategories([1, 2, 3, 4].map(i => ({category: 'c' + i, values: [i]})), 2);
out({two: two.map(s => [s.category, s.raw, s.top]), many: many.map(s => [s.category, s.raw, s.top]), empty: F.stackCategories([])});
""", F="finance.js")
    assert got["two"] == [["grocery", [0, 0, 30], [50, 0, 60]], ["sports", [50, 0, 30], [50, 0, 30]]]
    assert got["many"] == [["other", [3], [10]], ["c3", [3], [7]], ["c4", [4], [4]]]
    assert got["empty"] == []


def test_sort_merchants_and_salary_strip():
    got = run_js("""
const m = [{id: 'a', name: 'Billa', count: 2, sum: 30, category: 'grocery'}, {id: 'b', name: 'Aldi', count: 2, sum: 90, category: 'grocery'},
           {id: 'c', name: 'Shop <1>', count: 5, sum: 10, category: 'x'}];
out([F.sortMerchants(m, 'count').map(x => x.id), F.sortMerchants(m, 'sum').map(x => x.id), F.merchantsHtml(m, 'sum'),
     F.salaryStripSvg([], []), F.salaryStripSvg([{id: 's', date: '2024-06-28', amount: 2000}], [{id: 'j', date: '2024-05-15'}], 220),
     F.monthSeconds(['2024-04'])]);
""", F="finance.js")
    assert got[0] == ["c", "b", "a"] and got[1] == ["b", "a", "c"]
    assert "Shop &lt;1&gt;" in got[2] and "Sum ▼" in got[2]
    assert "No salary deposits" in got[3]
    assert '<circle cx="210.0"' in got[4] and '<line x1="10.0"' in got[4]
    assert got[5] == [1711929600]
