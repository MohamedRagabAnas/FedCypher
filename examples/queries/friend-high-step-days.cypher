MATCH (person:Person)-[:KNOWS]->(friend:Person)-[:HAS_ACTIVITY]->(activity:DailyActivity)
WHERE activity.steps > 10000
RETURN person.firstName AS person, friend.firstName AS friend, activity.date AS date, activity.steps AS steps
ORDER BY steps
