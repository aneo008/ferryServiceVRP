"""Integer linear programming model for ferry VRP. Defines and solves the DCVRPBTW optimisation."""

import os
import pandas as pd
import time as timer

from docplex.mp.model import Model
from lpTools import drawSolution, printRoutes
from utils import MapGraph, computeDistMatrix, computeDistMatrix2, separateTasks, FERRY_SPEED_KNOTS, FERRY_CAPACITY, TOUR_DURATION_MIN

time_start = timer.time()


def _log_solve_stats(tag, status, gap, objective, fuel, penalty, running_time, n_vars, n_constraints):
    """Append one solve's diagnostics to outputs/logs/solve_stats.csv (header written once)."""
    import csv
    dirName = os.path.dirname(os.path.abspath(__file__))
    logsDir = os.path.join(dirName, 'outputs', 'logs')
    os.makedirs(logsDir, exist_ok=True)
    statsPath = os.path.join(logsDir, 'solve_stats.csv')
    write_header = not os.path.exists(statsPath)
    with open(statsPath, 'a', newline='') as f:
        w = csv.writer(f)
        if write_header:
            w.writerow(['tag', 'status', 'gap', 'objective', 'fuelCost',
                        'penaltyCost', 'running_time', 'n_vars', 'n_constraints'])
        w.writerow([tag, status, gap, objective, fuel, penalty,
                    running_time, n_vars, n_constraints])

################################################################################################
#-------------------------df format-------------------------------------------------------------
# | Order_ID |     Request_Type         |    Zone   | Demand |    Start_TW   |   End_TW   |   Port
# | 0        | 0                        | Port Name | 0      |     TourStart     TourEnd  | Port Name
# | N        | 1=backhaul/pickup        | Zone Name | Amount | TourStart <=  x <= TourEnd | Port Name
# |          | 2=linehaul/delivery      |
################################################################################################

# Linear Programming Model formulation
def calculateRoute(numOfCustomers, numOfVehicles, df, launchlocation, log=True, tag=''):
    # Initialise model
    mdl = Model('VRP')

    # Enumerator of 1 - N
    C = [i for i in range(1, numOfCustomers + 1)]

    # Enumerator of 0 - N
    Cc = [0] + C

    # Enumerator of 1 - V
    numOfVehicles = [i for i in range(1, numOfVehicles + 1)]

    if launchlocation == None:
        distMatrix = computeDistMatrix(df, MapGraph)
    else:
        distMatrix = computeDistMatrix2(df, launchlocation)

    travDist = {(i, j): distMatrix[i][j] for i in Cc for j in Cc}
    travTime = {(i, j): distMatrix[i][j] / FERRY_SPEED_KNOTS for i in Cc for j in Cc}

    # Constants for computing penalty costs
    waitCost = 1
    delayCost = 1

    # Calculate service times, time windows, pickup and delivery volumes
    servTime = [0]
    readyTime = [0]
    dueTime = [0]
    p = [0]
    d = [0]
    for i in range(1, numOfCustomers+1):
        servTime.append(df.iloc[i, 3]) # Service time of request
        readyTime.append(df.iloc[i,4]) # Start of time window
        dueTime.append(df.iloc[i,5]) # End of time window
        if df.iloc[i,1] == 1: 
            p.append(df.iloc[i,3]) # Pickup
            d.append(0)
        else: 
            p.append(0)
            d.append(df.iloc[i,3]) # Delivery

    # Variable bounds, derived from the instance so the Big-M values below are tight.
    # load is capped by ferry capacity; arrival time t is confined to the tour window
    # (+ a full tour's buffer, so no soft time-window-late solution is ever cut).
    depot_ready = int(df.iloc[0, 4])
    depot_due = int(df.iloc[0, 5])
    if numOfCustomers >= 1:
        t_lb = min(min(readyTime[1:]), depot_ready)
        t_ub = max(max(dueTime[1:]), depot_due) + TOUR_DURATION_MIN
    else:
        t_lb = depot_ready
        t_ub = depot_due + TOUR_DURATION_MIN
    t_lb, t_ub = int(t_lb), int(t_ub)

    # Tight Big-M constants (replace the old global M = 1000, which weakened the LP relaxation)
    M_load = FERRY_CAPACITY + (max(p) if numOfCustomers >= 1 else 0)
    M_time = (t_ub - t_lb) + max(servTime) + max(travTime.values())

    # Decision variables set
    Load = [(i, v) for i in Cc for v in numOfVehicles]
    X = [(i, j, v) for i in Cc for j in Cc for v in numOfVehicles]
    T = [(i, v) for i in Cc for v in numOfVehicles]

    # Load decision variables
    load = mdl.integer_var_dict(Load, lb=0, ub=FERRY_CAPACITY, name='load')
    x = mdl.binary_var_dict(X, name='x')
    t = mdl.integer_var_dict(T, lb=t_lb, ub=t_ub, name='t')

    # Constraints

    # All launches must start at the depot
    mdl.add_constraints(mdl.sum(x[0, j, v] for j in Cc) == 1 for v in numOfVehicles)

    # All launches must return to depot
    if launchlocation == None:
        mdl.add_constraints(mdl.sum(x[i, 0, v] for i in Cc) == 1 for v in numOfVehicles)
    else:
        # Modified df, different from original. If calculating from launch location, have to include port as last point and change return constraint
        mdl.add_constraints(mdl.sum(x[i, numOfCustomers, v] for i in Cc) == 1 for v in numOfVehicles)
        mdl.add_constraints(mdl.sum(x[numOfCustomers, i, v] for i in Cc) == 0 for v in numOfVehicles)
        mdl.add_constraints(mdl.sum(x[i, 0, v]for i in Cc) == 0 for v in numOfVehicles)

    # All nodes must only be visited once by one launch
    mdl.add_constraints(mdl.sum(x[i, j, v] for i in Cc for v in numOfVehicles if j != i) == 1 for j in C)

    # All launches must exit the node they visited, no stopping allowed
    if launchlocation == None:
        mdl.add_constraints((mdl.sum(x[i, b, v] for i in Cc if i != b) - mdl.sum(x[b, j, v] for j in Cc if b != j)) == 0 for b in C for v in numOfVehicles)
    else:
        # Modified to ignore first and last node (ie non circular route)
        mdl.add_constraints((mdl.sum(x[i, b, v] for i in Cc if i != b) - mdl.sum(x[b, j, v] for j in Cc if b != j)) == 0 for b in C[0:-1] for v in numOfVehicles)

    # Launch's initial load equals to the total delivery demands in its route
    mdl.add_constraints((load[0, v] == mdl.sum(x[i, j, v]*d[j] for i in Cc for j in C if i != j)) for v in numOfVehicles)

    # Launch's load balance constraint between nodes i and j
    mdl.add_constraints((load[j, v] >= load[i, v] - d[j] + p[j] - M_load * (1 - x[i, j, v])) for i in Cc for j in C for v in numOfVehicles if i != j)

    # Total load of each launch at any node does not exceed maximum capacity
    mdl.add_constraints(load[j, v] <= FERRY_CAPACITY for j in Cc for v in numOfVehicles)

    # All launches depart the depot at tour departure time
    mdl.add_constraints(t[0, v] >= df.iloc[0,4] for v in numOfVehicles)

    # All launches return to the depot before next tour departure time
    mdl.add_constraints(t[0, v] <= df.iloc[0,5] for v in numOfVehicles)

    # Launch's travelling time balance constraint between nodes i and j
    mdl.add_constraints(t[j,v] >= t[i,v] + servTime[i] + travTime[i,j] - M_time *(1 - x[i,j,v]) for i in Cc for j in C for v in numOfVehicles if i != j)
    
    # Total tour duration is strictly less than 2.5hrs
    mdl.add_constraints(mdl.sum(x[i, j, v]*travTime[i, j] + x[i, j, v]*servTime[i] for i in Cc for j in C) <= TOUR_DURATION_MIN for v in numOfVehicles)
    mdl.add_constraints(mdl.sum(x[i, j, v]*travTime[i, j] + x[i, j, v]*servTime[i] for i in C for j in Cc) <= TOUR_DURATION_MIN for v in numOfVehicles)

    # Symmetry-breaking: the fleet is homogeneous, so force lower-indexed vehicles to be
    # used first. This collapses the V! equivalent relabellings the solver would otherwise
    # explore. used[v] == 1 iff vehicle v leaves the depot for a real customer (x[0,0,v]==0).
    if len(numOfVehicles) > 1:
        used = {v: mdl.sum(x[0, j, v] for j in C) for v in numOfVehicles}
        mdl.add_constraints(used[numOfVehicles[k]] >= used[numOfVehicles[k + 1]]
                            for k in range(len(numOfVehicles) - 1))

    # Objective function
    fuelCost = mdl.sum(travDist[i, j] * x[i, j, v] for i in Cc for j in Cc for v in numOfVehicles if i!=j)
    penaltyCost = mdl.sum((servTime[i])*mdl.max(waitCost*(readyTime[i]-t[i,v]),0,delayCost*(t[i,v]-dueTime[i])) for i in C for v in numOfVehicles)
    mdl.add_kpi(fuelCost, publish_name="KPI.FuelCost")
    mdl.add_kpi(penaltyCost, publish_name="KPI.PenaltyCost")
    obj_function = fuelCost + penaltyCost

    # Set time limit
    mdl.parameters.timelimit.set(60)

    # Solve objective function
    mdl.minimize(obj_function)
    time_solve = timer.time()
    solution = mdl.solve(log_output=log)
    time_end = timer.time()
    running_time = round(time_end - time_solve, 2)
    elapsed_time = round(time_end - time_start, 2)

    # Solve diagnostics: record whether the result is provably optimal or just the
    # best found within the 60s limit (the MIP gap), for analysis/reporting.
    details = mdl.solve_details
    status = details.status if details is not None else 'no details'
    try:
        gap = details.mip_relative_gap if details is not None else None
    except (AttributeError, Exception):
        gap = None
    n_vars = mdl.number_of_variables
    n_constraints = mdl.number_of_constraints

    actualVehicle_usage = 0
    if solution != None:
        route = [x[i, j, k] for i in Cc for j in Cc for k in numOfVehicles if x[i, j, k].solution_value == 1]
        set = [[i, j, k] for i in Cc for j in Cc for k in numOfVehicles if x[i, j, k].solution_value == 1]
        for k in numOfVehicles:
            if x[0, 0, k].solution_value == 0:
                actualVehicle_usage+=1
        obj_val = obj_function.solution_value
        fuel = solution.model.kpi_value_by_name("KPI.FuelCost")
        pen = solution.model.kpi_value_by_name("KPI.PenaltyCost")
        _log_solve_stats(tag, status, gap, obj_val, fuel, pen, running_time, n_vars, n_constraints)
        print('[solve] {}: status={}, gap={}, obj={}, time={}s'.format(tag or 'untagged', status, gap, obj_val, running_time))
        return route, set, actualVehicle_usage, obj_val, fuel, pen, running_time, elapsed_time
    else:
        _log_solve_stats(tag, status, gap, None, None, None, running_time, n_vars, n_constraints)
        print('[solve] {}: no feasible solution (status={})'.format(tag or 'untagged', status))
        return None, None, None, None, None, None, None, None

def main():
    import argparse
    import matplotlib.pyplot as plt
    argparser = argparse.ArgumentParser(description=__doc__)
    argparser.add_argument('--file', metavar='f', default='LT1', help='File name of test case') # Change the filename to run a different test case
    argparser.add_argument('--batch', metavar='b', default=False, help='Run all test cases from directory') # Change to True to run batch of test cases
    argparser.add_argument('--fleetsize', metavar='l', default='5', help='Total number of launches available')
    args = argparser.parse_args()
    testFile = args.file
    batch = args.batch
    fleet = int(args.fleetsize)

    # Directories
    dirName = os.path.dirname(os.path.abspath('__file__'))
    datasetsDir = os.path.join(dirName, 'datasets')
    outputsDir = os.path.join(dirName, 'outputs')
    outputsPlotsDir = os.path.join(outputsDir, 'plots', 'lpModel')
    if not os.path.exists(outputsPlotsDir):
        os.mkdir(outputsPlotsDir)

    # Anchorage map
    img = plt.imread("Port_Of_Singapore_Anchorages_Chartlet.png")
    
    if batch:
        testFiles = ['LT1.csv', 'LT2.csv', 'LL1.csv', 'LL2.csv', 'MT1.csv', 'MT2.csv', 'ML1.csv', 'ML2.csv',\
            'HT1.csv', 'HT2.csv', 'HL1.csv', 'HL2.csv', 'ET1.csv', 'ET2.csv', 'EL1.csv', 'EL2.csv',\
            'C1.csv','C2.csv','C3.csv','C4.csv','C5.csv','C6.csv', 'C7.csv','C8.csv',\
            'C9.csv','C10.csv','C11.csv','C12.csv', 'C13.csv', 'C14.csv'] # Full list of test cases
        files = testFiles # All possible test cases
    else:
        testFile+= '.csv'
        files = [testFile] # Single test case

    for file in files:
        fileName = os.path.join(datasetsDir, file)

        # Dataset
        order_df = pd.read_csv(fileName, encoding='latin1', on_bad_lines='warn')
        order_df = order_df.sort_values(by=['Start_TW','End_TW'])
        
        # Visualise map
        fig, ax = plt.subplots()
        ax.imshow(img)

        # Pre-optimisation step
        df_MSP, fleetsize_MSP, df_West, fleetsize_West = separateTasks(order_df, fleet)

        # Run LP Model
        route1, solutionSet_West, _, cost1, fc1, pc1, running_time1, _ = calculateRoute(len(df_West)-1, fleetsize_West, df_West,None)
        route2, solutionSet_MSP, _, cost2, fc2, pc2, running_time2, _ = calculateRoute(len(df_MSP)-1, fleetsize_MSP, df_MSP,None)
        
        # Results
        print(file)
        print('Port West')
        if route1 == None:
            print('No solution found')
        else:
            print('Solution set: ')
            print(solutionSet_West)
            printRoutes(solutionSet_West)
            print(f'Objective function cost (Total, Fuel, Penalty): {cost1}, {fc1}, {pc1}')
            print('Time taken to solve: ', running_time1)
            drawSolution(solutionSet_West, df_West, ax)

        print('\nPort MSP')
        if route2 == None:
            print('No solution found')
        else:
            print('Solution set: ')
            print(solutionSet_MSP)
            printRoutes(solutionSet_MSP)
            print(f'Objective function cost (Total, Fuel, Penalty): {cost2}, {fc2}, {pc2}')
            print('Time taken to solve: ', running_time2)
            drawSolution(solutionSet_MSP, df_MSP, ax)

        plt.show()

        # Uncomment the 2 lines below, to save the newly generated visualisation map
        # outputPlot = os.path.join(outputsPlotsDir, file.rsplit('.', 1)[0] + '.png')
        # fig.savefig(outputPlot)
        print('\n')

if __name__ == '__main__':

    try:
        main()
    except KeyboardInterrupt:
        pass
    finally:
        print('\ndone.')